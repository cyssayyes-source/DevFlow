import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const applicationDirectory = process.env.DEVFLOW_TEST_APPLICATION ?? desktop;
const root = await mkdtemp(path.join(tmpdir(), 'devflow-workbench-electron-'));
const profile = path.join(root, 'profile');
const chosen = path.join(root, 'project');
const output = path.resolve(desktop, '../output/playwright');
await mkdir(chosen);
await mkdir(output, { recursive: true });
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_RENDERER_URL;
let application;
let page;
const errors = [];
async function launch() {
  application = await electron.launch({ executablePath: require('electron'), args: [applicationDirectory, `--user-data-dir=${profile}`], cwd: desktop, env, timeout: 30_000 });
  page = await application.firstWindow();
  page.on('pageerror', (error) => errors.push(error.message));
  await page.waitForFunction(async () => (await window.devflowDesktop?.getBackendStatus())?.phase === 'ready', undefined, { timeout: 30_000 });
  await page.getByTestId('persistent-workbench').waitFor({ state: 'visible', timeout: 20_000 });
  await application.evaluate(({ dialog }, directory) => {
    dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [directory] });
    dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false });
  }, chosen);
}
async function stop() {
  await application.close();
  application = undefined;
}
try {
  await launch();
  const status = await page.evaluate(() => window.devflowDesktop.getBackendStatus());
  assert.ok(status.capabilities.includes('workbench.read'));
  assert.ok(status.capabilities.includes('workbench.create'));
  assert.ok(!status.capabilities.includes('run.control'));
  assert.ok(!status.capabilities.includes('run.create'));
  assert.ok(!status.capabilities.includes('artifacts.read'));
  assert.ok(!status.capabilities.includes('validation.read'));
  assert.deepEqual(await page.evaluate(() => window.devflowDesktop.readRunPage({ runId: 'run_unknown', version: 1,
    sequence: 0, collection: 'currentValidation', direction: 'first', page: 0 })), { ok: false, code: 'RUN_PAGE_UNAVAILABLE' });
  assert.deepEqual(await page.evaluate(() => window.devflowDesktop.readRunPage({ runId: 'run_demo', version: 1,
    sequence: 0, collection: 'artifacts', direction: 'first', page: 0 })), { ok: false, code: 'RUN_PAGE_UNAVAILABLE' });
  await page.getByRole('button', { name: '本地历史', exact: true }).click();
  assert.equal(await page.locator('.wb-chat-item').count(), 0);
  assert.equal(await page.locator('.wb-assistant-message').count(), 0);
  await page.getByRole('button', { name: '新会话', exact: true }).click();
  await page.getByRole('button', { name: '选择文件夹', exact: true }).click();
  await page.getByRole('button', { name: '添加', exact: true }).click();
  await page.getByRole('textbox', { name: '任务说明', exact: true }).fill('Historical local draft');
  await page.waitForFunction(() => localStorage.getItem('devflow.workbench.v1')?.includes('Historical local draft'));
  await page.getByRole('button', { name: '已登记工作区', exact: true }).click();
  const legacy = await page.evaluate(() => localStorage.getItem('devflow.workbench.v1'));
  assert.ok(legacy);
  await page.getByRole('button', { name: '添加工作区', exact: true }).first().click();
  await page.getByRole('button', { name: '选择文件夹', exact: true }).click();
  await page.locator('#workspace-name').fill('Persistent project');
  await page.getByRole('button', { name: '添加', exact: true }).click();
  await page.getByRole('button', { name: '新会话', exact: true }).waitFor();
  await page.getByRole('button', { name: '新会话', exact: true }).click();
  await page.locator('#server-session-title').fill('Persistent task');
  await page.getByRole('button', { name: '创建', exact: true }).click();
  await page.locator('#server-session-draft').fill('A retained draft, with no Run created.');
  assert.equal(await page.getByRole('button', { name: '发送', exact: true }).isDisabled(), true);
  const facts = await page.evaluate(async () => ({ workspaces: await window.devflowDesktop.listWorkspaces({}), sessions: await window.devflowDesktop.listSessions({}) }));
  assert.equal(facts.workspaces.ok, true);
  assert.equal(facts.sessions.ok, true);
  assert.equal(facts.workspaces.page.items.length, 1);
  assert.equal(facts.sessions.page.items.length, 1);
  const workspace = facts.workspaces.page.items[0];
  const session = facts.sessions.page.items[0];
  assert.deepEqual(await page.evaluate(() => JSON.parse(localStorage.getItem('devflow.workbench.server-drafts.v1'))),
    [{ sessionId: session.id, text: 'A retained draft, with no Run created.' }]);
  assert.equal(session.workspace_id, workspace.id);
  assert.equal(session.current_run, null);
  assert.equal(workspace.canonical_root.toLowerCase(), chosen.toLowerCase());
  assert.equal(await page.evaluate(() => localStorage.getItem('devflow.workbench.v1')), legacy);
  const duplicate = await page.evaluate(async () => {
    const api = window.devflowDesktop;
    const selection = await api.selectWorkspaceDirectory();
    const request = { requestId: crypto.randomUUID(), selectionId: selection.selectionId, name: 'Duplicate root' };
    const forged = await api.createWorkspace({ ...request, root: 'C:\\renderer-forged' });
    return { forged, actual: await api.createWorkspace(request) };
  });
  assert.equal(duplicate.forged.outcome, 'not_sent');
  assert.deepEqual(duplicate.actual, { outcome: 'rejected', code: 'WORKSPACE_CONFLICT' });
  const sameTitle = await page.evaluate(async (workspaceId) => window.devflowDesktop.createSession({ requestId: crypto.randomUUID(), workspaceId, title: 'Persistent task' }), workspace.id);
  assert.equal(sameTitle.outcome, 'accepted');
  assert.notEqual(sameTitle.value.id, session.id);
  const pages = await page.evaluate(async () => {
    const first = await window.devflowDesktop.listSessions({ limit: 1 });
    const second = await window.devflowDesktop.listSessions({ limit: 1, cursor: first.page.next_cursor });
    return { first, second };
  });
  assert.equal(pages.first.ok, true);
  assert.equal(pages.second.ok, true);
  assert.deepEqual([pages.first.page.items[0].id, pages.second.page.items[0].id], [session.id, sameTitle.value.id]);
  assert.equal(pages.second.page.next_cursor, null);
  await application.evaluate(async ({ BrowserWindow }, preload) => {
    const other = new BrowserWindow({ show: false, webPreferences: { preload, sandbox: true, contextIsolation: true, nodeIntegration: false } });
    await other.loadURL('devflow://app/');
  }, path.join(applicationDirectory, 'dist/electron/preload/index.cjs'));
  const other = application.windows().find((window) => window !== page);
  assert.ok(other);
  const foreign = await other.evaluate(async (workspaceId) => {
    const api = window.devflowDesktop;
    return Promise.all([api.listWorkspaces({}), api.listSessions({}),
      api.createWorkspace({ requestId: 'foreign', selectionId: 'forged', name: 'Foreign' }),
      api.createSession({ requestId: 'foreign', workspaceId, title: 'Foreign' })]);
  }, workspace.id);
  assert.ok(foreign.every((result) => result.code === 'WORKBENCH_INVALID_REQUEST'));
  await other.close();
  await page.screenshot({ path: path.join(output, 'workbench-installed-desktop.png') });
  await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setContentSize(640, 720));
  await page.screenshot({ path: path.join(output, 'workbench-installed-narrow.png') });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  await page.getByRole('button', { name: '本地历史', exact: true }).click();
  assert.equal(await page.getByTestId('persistent-workbench').count(), 0);
  assert.equal(await page.evaluate(() => localStorage.getItem('devflow.workbench.v1')), legacy);
  await stop();

  await launch();
  const restarted = await page.evaluate(async (cursor) => ({ workspaces: await window.devflowDesktop.listWorkspaces({}), sessions: await window.devflowDesktop.listSessions({}), expired: await window.devflowDesktop.listSessions({ limit: 1, cursor }) }), pages.first.page.next_cursor);
  assert.deepEqual(restarted.workspaces, facts.workspaces);
  assert.equal(restarted.sessions.ok, true);
  assert.deepEqual(restarted.sessions.page.items.map((item) => item.id), [session.id, sameTitle.value.id]);
  assert.deepEqual(restarted.expired, { ok: false, code: 'INVALID_WORKBENCH_CURSOR' });
  await page.locator(`[data-session-id="${session.id}"]`).click();
  assert.equal(await page.locator(`[data-session-id="${session.id}"]`).getAttribute('aria-current'), 'true');
  assert.equal(await page.locator('#server-session-draft').inputValue(), 'A retained draft, with no Run created.');
  assert.equal(await page.evaluate(() => localStorage.getItem('devflow.workbench.v1')), legacy);
  assert.deepEqual(errors, []);
  await stop();
  const build = JSON.parse(await readFile(path.join(applicationDirectory, '.backend-runtime/build.json'), 'utf8'));
  console.log(JSON.stringify({ verified: ['actual_native_selection_and_main_ipc', 'installed_workspace_session_creation', 'no_run_creation', 'forged_root_rejected',
    'duplicate_workspace_conflict', 'same_title_distinct_sessions', 'bounded_pages', 'foreign_window_rejected', 'persistent_ids_after_restart', 'old_cursor_rejected',
    'draft_retained', 'legacy_local_history_preserved', 'desktop_and_narrow_layout'], build }));
} catch (error) {
  await page?.screenshot({ path: path.join(output, 'workbench-failure.png') }).catch(() => undefined);
  throw error;
} finally {
  if (application) {
    await application.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); }).catch(() => undefined);
    await stop();
  }
  assert.equal(path.dirname(root), path.resolve(tmpdir()));
  assert.ok(path.basename(root).startsWith('devflow-workbench-electron-'));
  await rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
