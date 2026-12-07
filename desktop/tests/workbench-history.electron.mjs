import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, mkdir, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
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
const profile = await mkdtemp(path.join(tmpdir(), 'devflow-workbench-history-'));
const output = path.resolve(desktop, '../output/playwright');
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_RENDERER_URL;
const errors = [];
let application;
let page;
const seed = async (...args) => JSON.parse((await execute(path.join(installation, 'python/python.exe'), ['-I',
  path.join(desktop, 'tests/run-observation-seed.py'), path.join(installation, 'application'), path.join(profile, 'backend'), ...args],
{ encoding: 'utf8', windowsHide: true, timeout: 30_000 })).stdout);
async function launch() {
  application = await electron.launch({ executablePath: require('electron'), args: [applicationDirectory, `--user-data-dir=${profile}`], cwd: desktop, env, timeout: 30_000 });
  page = await application.firstWindow();
  page.setDefaultTimeout(15_000);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.waitForFunction(async () => (await window.devflowDesktop?.getBackendStatus())?.phase === 'ready', undefined, { timeout: 30_000 });
  await page.getByTestId('persistent-workbench').waitFor();
  await application.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); });
}
async function close() {
  await application.evaluate(() => globalThis.historyPageDelay?.release?.());
  await application.close();
  application = undefined;
}
async function select(selection) {
  await page.locator(`[data-session-id="${selection.sessionId}"]`).click();
  await page.waitForFunction((runId) => document.querySelector('.run-facts-identity code')?.textContent === runId, selection.runId);
  assert.equal(await page.locator('.run-facts-stale').count(), 0);
}
async function messages() { await page.getByRole('tab', { name: '消息', exact: true }).click(); }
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
  assert.equal(await page.getByRole('region', { name: '任务操作', exact: true }).count(), 0);
  assert.equal(await page.getByRole('region', { name: '工具审批', exact: true }).count(), 0);
  assert.deepEqual(await page.evaluate((runId) => window.devflowDesktop.cancelRun({ runId, idempotencyKey: 'unavailable_control',
    body: { expected_run_version: 1 } }), original.runId), { outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' });
  await messages();
  await page.getByText('Observe persisted fixture', { exact: true }).waitFor();
  await page.getByText('查看正文', { exact: true }).click();
  await page.waitForFunction(() => document.querySelector('.projection-text')?.textContent?.endsWith('\u{1f600}'));
  const firstText = await page.locator('.projection-text').textContent();
  assert.equal([...firstText].length, 16_384);
  await page.locator('.projection-content').getByRole('button', { name: '下一页', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('.projection-text')?.textContent?.startsWith('<img'));
  assert.equal(firstText + await page.locator('.projection-text').textContent(), projection.text);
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
  await page.locator('.run-facts-pagination').getByRole('button', { name: '下一页', exact: true }).click();
  const delayedDeadline = Date.now() + 10_000;
  while (!await application.evaluate(() => Boolean(globalThis.historyPageDelay.release))) {
    assert.ok(Date.now() < delayedDeadline, 'The real message page was not received');
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
  await select(related);
  await messages();
  await page.getByText(related.text, { exact: true }).waitFor();
  await application.evaluate(() => { globalThis.historyPageDelay.restore(); globalThis.historyPageDelay.release(); });
  await page.waitForTimeout(100);
  assert.equal(await application.evaluate(() => globalThis.historyPageDelay.returned), true);
  assert.equal(await page.locator('.run-facts-identity code').textContent(), related.runId);
  assert.equal(await page.getByText(notes.last_text, { exact: true }).count(), 0);
  assert.equal(await page.locator('.projection-content').count(), 0);
  const oldPage = await page.evaluate((selection) => window.devflowDesktop.readRunPage({ runId: selection.runId,
    version: 1, sequence: 1, collection: 'messages', direction: 'first', page: 0 }), original);
  assert.equal(oldPage.code, 'RUN_PAGE_CHANGED');

  await select(original);
  await messages();
  await page.locator('.run-facts-pagination').getByRole('button', { name: '下一页', exact: true }).click();
  await page.getByText(notes.last_text, { exact: true }).waitFor();
  assert.equal(await page.getByText(related.text, { exact: true }).count(), 0);
  await page.locator(`[data-session-id="${related.emptySessionId}"]`).click();
  await page.getByRole('heading', { name: '尚未开始任务', exact: true }).waitFor();
  assert.equal(await page.locator('.run-facts').count(), 0);
  assert.equal(await page.getByRole('button', { name: '发送', exact: true }).isDisabled(), true);
  await page.locator('#server-session-draft').fill('Empty session draft stays separate');
  await select(related);
  assert.equal(await page.locator('#server-session-draft').inputValue(), '');
  await select(original);
  await messages();
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'workbench-history-desktop.png') });
  await close();

  await launch();
  const terminal = await currentRuns();
  assert.ok(terminal.filter((item) => item.current_run).every((item) => item.current_run.status === 'cancelled'));
  await select(original);
  await page.getByText('已取消', { exact: true }).waitFor();
  await messages();
  await page.locator('.run-facts-pagination').getByRole('button', { name: '下一页', exact: true }).click();
  await page.locator('article[aria-label="正式结果"]').waitFor();
  assert.equal(await page.getByText(notes.last_text, { exact: true }).count(), 1);
  await page.locator(`[data-session-id="${related.emptySessionId}"]`).click();
  assert.equal(await page.locator('#server-session-draft').inputValue(), 'Empty session draft stays separate');
  await close();

  const next = await seed('next', original.runId);
  await launch();
  const restarted = await currentRuns();
  assert.equal(restarted.find((item) => item.id === original.sessionId).current_run.id, next.runId);
  await select(next);
  await messages();
  // Session history includes the old Run; current-Run pages must filter it without losing the cursor.
  for (let index = 0; index < 3 && await page.getByText(next.text, { exact: true }).count() === 0; index++) {
    await page.locator('.run-facts-pagination').getByRole('button', { name: '下一页', exact: true }).click();
    await page.waitForFunction(() => !document.querySelector('.run-facts-pagination [role="status"]'));
  }
  await page.getByText(next.text, { exact: true }).waitFor();
  assert.equal(await page.getByText('Observe persisted fixture', { exact: true }).count(), 0);
  assert.equal(await page.getByText(notes.last_text, { exact: true }).count(), 0);
  assert.equal(await page.locator('article[aria-label="正式结果"]').count(), 0);
  assert.deepEqual(errors, []);
  await close();
  const build = JSON.parse(await readFile(path.join(installation, 'build.json'), 'utf8'));
  console.log(JSON.stringify({ verified: ['actual_session_current_run_selection', 'two_run_switch', 'delayed_original_http_page_discarded',
    'paged_unicode_projection', 'escaped_content', 'empty_session_draft_isolation', 'queued_owner_shutdown_terminal_discovery',
    'formal_result_beyond_first_page', 'new_current_run_excludes_old_history'], build }));
} catch (error) {
  await mkdir(output, { recursive: true });
  await page?.screenshot({ path: path.join(output, 'workbench-history-failure.png') }).catch(() => undefined);
  throw error;
} finally {
  if (application) await close();
  assert.equal(path.dirname(profile), path.resolve(tmpdir()));
  assert.ok(path.basename(profile).startsWith('devflow-workbench-history-'));
  await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
