import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, mkdir, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const require = createRequire(import.meta.url);
const execute = promisify(execFile);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const applicationDirectory = process.env.DEVFLOW_TEST_APPLICATION ?? desktop;
const installation = path.join(applicationDirectory, '.backend-runtime');
const fixtureRoot = path.resolve(desktop, '../.local/test-fixtures');
await mkdir(fixtureRoot, { recursive: true });
const retainedFixtures = (await readdir(fixtureRoot)).filter((name) => name.startsWith('workbench-history-'));
if (process.env.DEVFLOW_KEEP_TEST_FIXTURE === '1' && retainedFixtures.length > 0)
  throw new Error(`A retained history fixture already exists: ${path.join(fixtureRoot, retainedFixtures[0])}`);
const profile = await mkdtemp(path.join(fixtureRoot, 'workbench-history-'));
const output = path.resolve(desktop, '../output/playwright');
const diagnostics = path.resolve(desktop, '../.local/acceptance-diagnostics/workbench-history');
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_RENDERER_URL;
const errors = [];
let application;
let page;
let passed = false;
const seed = async (...args) => JSON.parse((await execute(path.join(installation, 'python/python.exe'), ['-I',
  path.join(desktop, 'tests/run-observation-seed.py'), path.join(installation, 'application'), path.join(profile, 'backend'), ...args],
{ encoding: 'utf8', windowsHide: true, timeout: 30_000 })).stdout);
async function launch() {
  application = await electron.launch({ executablePath: require('electron'), args: [applicationDirectory, `--user-data-dir=${profile}`], cwd: desktop, env, timeout: 30_000 });
  page = await application.firstWindow();
  await application.evaluate(({ BrowserWindow }) => {
    for (const window of BrowserWindow.getAllWindows()) if (!window.isDestroyed()) window.hide();
  });
  await application.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); });
  page.setDefaultTimeout(60_000);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.waitForFunction(async () => (await window.devflowDesktop?.getBackendStatus())?.phase === 'ready', undefined, { timeout: 60_000 });
  await page.getByTestId('persistent-workbench').waitFor({ timeout: 60_000 });
}
async function close() {
  await application.evaluate(() => globalThis.historyPageDelay?.release?.());
  const current = application;
  let exited = false;
  const closed = current.waitForEvent('close', { timeout: 60_000 }).then(() => { exited = true; }, () => undefined);
  await current.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().find((item) => !item.isDestroyed())?.close());
  const deadline = Date.now() + 60_000;
  while (!exited && Date.now() < deadline) {
    if (page.isClosed()) { exited = true; break; }
    try {
      const dialog = page.locator('.app-native-dialog');
      if (await dialog.count()) {
        const text = await dialog.innerText();
        if (/取消未结束任务并退出|尚未确认安全退出|后端已异常退出|Cancel unfinished tasks|Safe shutdown|backend has exited/i.test(text))
          await dialog.getByRole('button').last().click();
      }
    } catch (error) {
      if (page.isClosed()) { exited = true; break; }
      throw error;
    }
    if (!exited) await new Promise((resolve) => setTimeout(resolve, 100));
    if (page.isClosed()) exited = true;
  }
  if (!exited) throw new Error('Electron did not exit after the shutdown confirmation');
  await closed;
  application = undefined;
}
async function select(selection) {
  await page.locator(`[data-session-id="${selection.sessionId}"]`).click();
  await page.locator(`.conversation-turn[data-run-id="${selection.runId}"]`).waitFor();
}
async function messages(selection) {
  const process = page.locator(`.conversation-turn[data-run-id="${selection.runId}"] details.conversation-process`);
  if (!(await process.evaluate((element) => element.open))) await process.locator('summary').click();
  await process.getByRole('button', { name: '任务详情', exact: true }).click();
  await page.getByLabel('记录类型').selectOption('messages');
}
async function currentRuns() {
  const result = await page.evaluate(() => window.devflowDesktop.listSessions({}));
  assert.equal(result.ok, true);
  return result.page.items;
}
try {
  const original = await seed();
  const projection = await seed('projection', original.runId);
  const notes = await seed('append', original.runId, '55');
  const related = await seed('related', original.runId);
  await launch();
  const initial = await currentRuns();
  assert.equal(initial.find((item) => item.id === original.sessionId).current_run.id, original.runId);
  assert.equal(initial.find((item) => item.id === related.emptySessionId).current_run, null);
  await select(original);
  assert.equal(await page.getByRole('region', { name: '任务操作', exact: true }).count(), 1);
  assert.equal(await page.getByRole('region', { name: '工具审批', exact: true }).count(), 0);
  assert.deepEqual(await page.evaluate((runId) => window.devflowDesktop.cancelRun({ runId, idempotencyKey: 'unavailable_control',
    body: { expected_run_version: 1 } }), original.runId), { outcome: 'rejected', code: 'RUN_NATIVE_CONFIRMATION_REQUIRED' });
  await messages(original);
  const inspector = page.locator('.execution-inspector');
  await inspector.getByText('Observe persisted fixture', { exact: true }).waitFor();
  await inspector.getByText('查看正文', { exact: true }).click();
  await page.waitForFunction(() => document.querySelector('.execution-inspector .projection-text')?.textContent?.endsWith('\u{1f600}'));
  const firstText = await inspector.locator('.projection-text').textContent();
  assert.equal([...firstText].length, 16_384);
  await inspector.locator('.projection-content').getByRole('button', { name: '下一页', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('.execution-inspector .projection-text')?.textContent?.startsWith('<img'));
  assert.equal(firstText + await inspector.locator('.projection-text').textContent(), projection.text);
  assert.equal(await page.evaluate(() => window.injected), undefined);

  // Delay an actual response after HTTP completes; keep the original transport and cancellation path.
  await application.evaluate(async (_electron, options) => {
    const { BackendHttpTransport } = process.getBuiltinModule('module').createRequire(options.module)(options.module);
    const originalRequest = BackendHttpTransport.prototype.request;
    const state = globalThis.historyPageDelay = { release: null, returned: false, restore: () => { BackendHttpTransport.prototype.request = originalRequest; } };
    BackendHttpTransport.prototype.request = async function(request, requestOptions) {
      const response = await originalRequest.call(this, request, requestOptions);
      if (request.operation === 'listMessages' && request.id === options.sessionId && request.query?.cursor) {
        await new Promise((resolve) => { state.release = resolve; });
        state.returned = true;
      }
      return response;
    };
  }, { module: path.join(applicationDirectory, 'dist/electron/main/backend/httpTransport.js'), sessionId: original.sessionId });
  await page.getByRole('button', { name: '关闭详情', exact: true }).click();
  await page.getByRole('button', { name: '继续读取会话记录', exact: true }).click();
  const delayedDeadline = Date.now() + 10_000;
  while (!await application.evaluate(() => Boolean(globalThis.historyPageDelay.release))) {
    assert.ok(Date.now() < delayedDeadline, 'The real message page was not received');
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
  await select(related);
  await messages(related);
  await page.locator('.conversation-timeline').getByText(related.text, { exact: true }).waitFor();
  await application.evaluate(() => { globalThis.historyPageDelay.restore(); globalThis.historyPageDelay.release(); });
  await page.waitForTimeout(100);
  assert.equal(await application.evaluate(() => globalThis.historyPageDelay.returned), true);
  await page.locator(`.conversation-turn[data-run-id="${related.runId}"]`).waitFor();
  assert.equal(await page.locator('.conversation-timeline').getByText(notes.last_text, { exact: true }).count(), 0);
  assert.equal(await page.locator('.projection-content').count(), 0);
  const oldPage = await page.evaluate((selection) => window.devflowDesktop.readRunPage({ runId: selection.runId,
    version: 1, sequence: 1, collection: 'messages', direction: 'first', page: 0 }), original);
  assert.equal(oldPage.code, 'RUN_PAGE_CHANGED');

  await select(original);
  await messages(original);
  await page.locator('.execution-inspector .run-facts-pagination').getByRole('button', { name: '下一页', exact: true }).click();
  await page.locator('.execution-inspector').getByText(notes.last_text, { exact: true }).waitFor();
  assert.equal(await page.locator('.execution-inspector').getByText(related.text, { exact: true }).count(), 0);
  await page.locator(`[data-session-id="${related.emptySessionId}"]`).click();
  await page.getByText('从这里开始', { exact: true }).waitFor();
  assert.equal(await page.locator('.conversation-turn').count(), 0);
  await page.getByRole('textbox', { name: '任务说明', exact: true }).fill('Empty session draft stays separate');
  await select(related);
  assert.equal(await page.getByRole('textbox', { name: '补充要求', exact: true }).inputValue(), '');
  await select(original);
  await messages(original);
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'workbench-history-desktop.png') });
  await close();

  await launch();
  const terminal = await currentRuns();
  assert.ok(terminal.filter((item) => item.current_run).every((item) => item.current_run.status === 'cancelled'));
  await select(original);
  await page.locator('.conversation-turn').getByText('本轮已取消', { exact: true }).waitFor();
  await messages(original);
  await page.locator('.execution-inspector .run-facts-pagination').getByRole('button', { name: '下一页', exact: true }).click();
  await page.locator('.execution-inspector article[aria-label="正式结果"]').waitFor();
  assert.equal(await page.locator('.execution-inspector').getByText(notes.last_text, { exact: true }).count(), 1);
  await page.locator(`[data-session-id="${related.emptySessionId}"]`).click();
  assert.equal(await page.getByRole('textbox', { name: '任务说明', exact: true }).inputValue(), 'Empty session draft stays separate');
  await close();

  const next = await seed('next', original.runId);
  await launch();
  const restarted = await currentRuns();
  assert.equal(restarted.find((item) => item.id === original.sessionId).current_run.id, next.runId);
  await select(next);
  await messages(next);
  const currentRunInspector = page.locator('.execution-inspector');
  await currentRunInspector.getByText(next.text, { exact: true }).waitFor();
  assert.equal(await currentRunInspector.getByText('Observe persisted fixture', { exact: true }).count(), 0);
  assert.equal(await currentRunInspector.getByText(notes.last_text, { exact: true }).count(), 0);
  assert.equal(await page.locator('.execution-inspector article[aria-label="正式结果"]').count(), 0);
  assert.deepEqual(errors, []);
  await close();
  const build = JSON.parse(await readFile(path.join(installation, 'build.json'), 'utf8'));
  passed = true;
  console.log(JSON.stringify({ verified: ['actual_session_current_run_selection', 'two_run_switch', 'delayed_original_http_page_discarded',
    'paged_unicode_projection', 'escaped_content', 'empty_session_draft_isolation', 'queued_owner_shutdown_terminal_discovery',
    'formal_result_beyond_first_page', 'new_current_run_excludes_old_history'], build }));
} catch (error) {
  const state = {
    error: error instanceof Error ? { name: error.name, message: error.message } : String(error),
    errors,
    backend: null,
    pageText: null,
  };
  if (page && !page.isClosed()) {
    try { state.backend = await page.evaluate(() => window.devflowDesktop.getBackendStatus()); } catch { /* Keep diagnostics non-blocking. */ }
    try { state.pageText = (await page.locator('body').innerText()).slice(0, 8000); } catch { /* Keep diagnostics non-blocking. */ }
  }
  await mkdir(diagnostics, { recursive: true });
  await writeFile(path.join(diagnostics, 'failure.json'), `${JSON.stringify(state, null, 2)}\n`);
  console.error('History acceptance failed:', state);
  await mkdir(output, { recursive: true });
  await page?.screenshot({ path: path.join(output, 'workbench-history-failure.png') }).catch(() => undefined);
  throw error;
} finally {
  if (application) await close();
  assert.equal(path.dirname(profile), fixtureRoot);
  assert.ok(path.basename(profile).startsWith('workbench-history-'));
  if (process.env.DEVFLOW_KEEP_TEST_FIXTURE !== '1' || passed)
    await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  else console.log('Retained test fixture:', profile);
}
