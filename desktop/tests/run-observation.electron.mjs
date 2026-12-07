import assert from 'node:assert/strict';
import { mkdtemp, mkdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const profile = await mkdtemp(path.join(tmpdir(), 'devflow-observation-'));
const output = path.resolve(desktop, '../output/playwright');
const environment = { ...process.env };
delete environment.ELECTRON_RUN_AS_NODE;
delete environment.DEVFLOW_RENDERER_URL;
let application;
try {
  application = await electron.launch({ executablePath: require('electron'),
    args: [desktop, `--user-data-dir=${profile}`], cwd: desktop, env: environment, timeout: 30_000 });
  const page = await application.firstWindow();
  await page.waitForFunction(() => typeof window.devflowDesktop?.observeRun === 'function');
  const deadline = Date.now() + 30_000;
  for (;;) {
    const status = await page.evaluate(() => window.devflowDesktop.getBackendStatus());
    if (status.phase === 'ready') { assert.ok(status.capabilities.includes('run.observe')); break; }
    assert.ok(Date.now() < deadline, `Readiness timeout: ${JSON.stringify(status)}`);
    await page.waitForTimeout(100);
  }
  const security = await application.evaluate(({ BrowserWindow }) => {
    const window = BrowserWindow.getAllWindows()[0];
    const settings = window.webContents.getLastWebPreferences();
    return { sandbox: settings.sandbox, contextIsolation: settings.contextIsolation, nodeIntegration: settings.nodeIntegration };
  });
  assert.deepEqual(security, { sandbox: true, contextIsolation: true, nodeIntegration: false });
  const inspect = async (target) => target.evaluate(async () => {
    const api = window.devflowDesktop;
    const observation = await new Promise((resolve) => {
      let stop;
      stop = api.observeRun({ runId: 'run_demo', sessionId: 'session_demo', workspaceId: 'workspace_demo' }, (update) => {
        if (update.kind === 'state' && update.state.connection !== 'blocked') return;
        resolve(update);
        stop?.();
      });
    });
    const controls = await Promise.all(['pauseRun', 'continueRun', 'submitGuidance', 'answerQuestion', 'cancelRun',
      'decideApproval', 'recoverRun', 'retryRun'].map((method) => api[method]({ runId: 'run_demo', idempotencyKey: 'one', body: {} })));
    const content = await api.readProjection({ run_id: 'run_unknown', artifact_id: 'projection_unknown', sha256: 'a'.repeat(64), offset: 0, limit: 2 });
    const page = await api.readRunPage({ runId: 'run_demo', version: 1, sequence: 0, collection: 'tools', direction: 'first', page: 0 });
    const review = await api.readApprovalReview({ runId: 'run_demo', approvalId: 'approval_demo', revision: 1, version: 1, bindingHash: 'a'.repeat(64) });
    return { observation, controls, content, page, review, status: await api.getBackendStatus(), keys: Object.keys(api).sort(), nodeAvailable: typeof window.require !== 'undefined' };
  });
  const result = await inspect(page);
  assert.equal(result.observation.kind, 'state');
  assert.equal(result.observation.state.connection, 'blocked');
  assert.equal(result.observation.state.error, 'BACKEND_HTTP_404');
  assert.equal(result.nodeAvailable, false);
  assert.ok(!JSON.stringify(result.status).includes(profile));
  assert.equal(Object.hasOwn(result.status, 'token'), false);
  assert.equal(Object.hasOwn(result.status, 'port'), false);
  assert.deepEqual(result.controls, Array.from({ length: 8 }, () => ({ outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' })));
  assert.deepEqual(result.keys, ['answerQuestion', 'cancelProviderConnection', 'cancelRun', 'cancelWorkspaceDirectory', 'continueRun', 'createSession', 'createWorkspace', 'decideApproval',
    'getBackendStatus', 'listSessions', 'listWorkspaces', 'observeRun', 'pauseRun', 'prepareProviderConnection', 'readApprovalReview', 'readProjection', 'readRunPage', 'recoverRun', 'retryRun', 'selectWorkspaceDirectory',
    'submitGuidance', 'testProviderConnection']);

  await application.evaluate(async ({ BrowserWindow }, preload) => {
    const other = new BrowserWindow({ show: false,
      webPreferences: { preload, sandbox: true, contextIsolation: true, nodeIntegration: false } });
    await other.loadURL('devflow://app/');
  }, path.join(desktop, 'dist/electron/preload/index.cjs'));
  const other = application.windows().find((window) => window !== page);
  assert.ok(other);
  await other.waitForFunction(() => typeof window.devflowDesktop?.observeRun === 'function');
  const foreign = await inspect(other);
  assert.deepEqual(foreign.observation, { kind: 'error', code: 'INVALID_OBSERVATION' });
  assert.deepEqual(foreign.controls, Array.from({ length: 8 }, () => ({ outcome: 'not_sent', code: 'INVALID_COMMAND' })));
  assert.equal(foreign.status.code, 'BACKEND_STATUS_UNAVAILABLE');
  assert.deepEqual(foreign.content, { ok: false, code: 'PROJECTION_INVALID_REQUEST' });
  assert.deepEqual(foreign.page, { ok: false, code: 'RUN_PAGE_INVALID' });
  assert.deepEqual(foreign.review, { ok: false, code: 'APPROVAL_REVIEW_INVALID' });
  assert.deepEqual(result.review, { ok: false, code: 'APPROVAL_REVIEW_CHANGED' });
  await other.close();
  await page.reload();
  await page.waitForFunction(() => typeof window.devflowDesktop?.observeRun === 'function');
  const reloaded = await inspect(page);
  assert.equal(reloaded.observation.kind, 'state');
  assert.equal(reloaded.observation.state.error, 'BACKEND_HTTP_404');
  assert.deepEqual(reloaded.controls, Array.from({ length: 8 }, () => ({ outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' })));
  await page.locator('.wb-shell').waitFor({ state: 'visible', timeout: 20_000 });
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'run-observation-electron.png') });
  console.log('Electron observation/control boundary passed: sandbox/preload, real missing-Run error, eight unavailable commands, foreign window, reload.');
} finally {
  await application?.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); }).catch(() => undefined);
  await application?.close();
  assert.equal(path.dirname(profile), path.resolve(tmpdir()));
  assert.ok(path.basename(profile).startsWith('devflow-observation-'));
  await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
