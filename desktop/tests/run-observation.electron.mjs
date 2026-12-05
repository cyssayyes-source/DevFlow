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
        resolve(update);
        stop?.();
      });
    });
    const controls = await Promise.all(['pauseRun', 'continueRun', 'submitGuidance', 'answerQuestion', 'cancelRun',
      'decideApproval', 'recoverRun', 'retryRun'].map((method) => api[method]({ runId: 'run_demo', idempotencyKey: 'one', body: {} })));
    const content = await api.readProjection({ run_id: 'run_unknown', artifact_id: 'projection_unknown', sha256: 'a'.repeat(64), offset: 0, limit: 2 });
    return { observation, controls, content, status: await api.getBackendStatus(), keys: Object.keys(api).sort(), nodeAvailable: typeof window.require !== 'undefined' };
  });
  const result = await inspect(page);
  assert.deepEqual(result.observation, { kind: 'error', code: 'BACKEND_UNAVAILABLE' });
  assert.equal(result.nodeAvailable, false);
  assert.ok(!JSON.stringify(result.status).includes(profile));
  assert.equal(Object.hasOwn(result.status, 'token'), false);
  assert.equal(Object.hasOwn(result.status, 'port'), false);
  assert.deepEqual(result.controls, Array.from({ length: 8 }, () => ({ outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' })));
  assert.deepEqual(result.keys, ['answerQuestion', 'cancelProviderConnection', 'cancelRun', 'continueRun', 'decideApproval',
    'getBackendStatus', 'observeRun', 'pauseRun', 'prepareProviderConnection', 'readProjection', 'recoverRun', 'retryRun', 'selectWorkspaceDirectory',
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
  await other.close();
  await page.reload();
  await page.waitForFunction(() => typeof window.devflowDesktop?.observeRun === 'function');
  const reloaded = await inspect(page);
  assert.deepEqual(reloaded.observation, { kind: 'error', code: 'BACKEND_UNAVAILABLE' });
  assert.deepEqual(reloaded.controls, Array.from({ length: 8 }, () => ({ outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' })));
  await page.locator('.wb-shell').waitFor({ state: 'visible', timeout: 20_000 });
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'run-observation-electron.png') });
  console.log('Electron observation/control boundary passed: sandbox/preload, eight concrete commands, unavailable binding, foreign window, reload.');
} finally {
  await application?.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); }).catch(() => undefined);
  await application?.close();
  assert.equal(path.dirname(profile), path.resolve(tmpdir()));
  assert.ok(path.basename(profile).startsWith('devflow-observation-'));
  await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
