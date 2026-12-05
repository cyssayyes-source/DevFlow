import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const profile = await mkdtemp(path.join(tmpdir(), 'devflow-lifecycle-electron-'));
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_RENDERER_URL;
let application;
let locker;
let lockExit;
async function waitStatus(page, predicate, timeout = 30_000) {
  const deadline = Date.now() + timeout;
  let state;
  do {
    state = await page.evaluate(() => window.devflowDesktop?.getBackendStatus());
    if (state && predicate(state)) return state;
    await page.waitForTimeout(100);
  } while (Date.now() < deadline);
  assert.fail(`Backend status deadline: ${JSON.stringify(state)}`);
}
try {
  application = await electron.launch({ executablePath: require('electron'), args: [desktop, `--user-data-dir=${profile}`],
    cwd: desktop, env, timeout: 30_000 });
  const page = await application.firstWindow();
  const status = await waitStatus(page, (value) => value.phase === 'ready');
  assert.ok(status.capabilities.includes('desktop.owner_watch'));
  assert.equal(status.capabilities.includes('run.control'), false);
  assert.equal(status.backendExit, null);
  assert.ok(!JSON.stringify(status).includes(profile));
  await page.locator('.wb-backend-status').waitFor();
  await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setContentSize(640, 720));
  await page.waitForTimeout(150);
  await page.locator('.wb-mobile-backdrop').click({ position: { x: 500, y: 100 } });
  await page.locator('.wb-resources .resources-panel-header > button').last().click();
  await page.locator('.wb-backend-status').waitFor({ state: 'visible' });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  await mkdir(path.join(desktop, '../output/playwright'), { recursive: true });
  await page.screenshot({ path: path.join(desktop, '../output/playwright/application-lifecycle-narrow.png') });
  await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setContentSize(1440, 900));
  await application.evaluate(({ dialog }) => {
    globalThis.dialogs = [];
    globalThis.confirmExit = false;
    dialog.showMessageBox = async (_owner, options) => {
      globalThis.dialogs.push(options);
      return { response: globalThis.confirmExit && options.type === 'question' ? 1 : 0, checkboxChecked: false };
    };
  });
  await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].close());
  await page.waitForTimeout(150);
  assert.equal(page.isClosed(), false);
  assert.equal((await page.evaluate(() => window.devflowDesktop.getBackendStatus())).phase, 'ready');
  const data = await application.evaluate(({ app }) => app.getPath('userData'));
  assert.equal(path.resolve(data), path.resolve(profile));
  locker = spawn(path.join(desktop, '.backend-runtime/python/python.exe'), ['-I', '-c',
    'import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute("BEGIN IMMEDIATE");print("locked",flush=True);sys.stdin.buffer.read();c.rollback();c.close()',
    path.join(data, 'backend/business.sqlite3')], { windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
  lockExit = once(locker, 'exit');
  locker.stderr.resume();
  const locked = await Promise.race([once(locker.stdout, 'data'), lockExit.then(() => { throw new Error('lock failed'); })]);
  assert.equal(locked[0].toString().trim(), 'locked');
  await application.evaluate(({ app }) => { globalThis.confirmExit = true; app.quit(); });
  const waiting = await waitStatus(page, (value) => value.code === 'SHUTDOWN_WAIT_TIMEOUT', 25_000);
  assert.ok(waiting.shutdown.pendingDrain.length > 0);
  assert.equal(page.isClosed(), false);
  assert.equal(await application.evaluate(() => globalThis.dialogs.some((value) => value.type === 'warning')), true);
  await mkdir(path.join(desktop, '../output/playwright'), { recursive: true });
  await page.screenshot({ path: path.join(desktop, '../output/playwright/application-shutdown-waiting.png') });
  locker.stdin.end();
  assert.equal((await lockExit)[0], 0);
  await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].close());
  await application.waitForEvent('close', { timeout: 25_000 });
  application = undefined;

  application = await electron.launch({ executablePath: require('electron'), args: [desktop, `--user-data-dir=${profile}`], cwd: desktop, env });
  const restarted = await application.firstWindow();
  await waitStatus(restarted, (value) => value.phase === 'ready');
  await application.evaluate(() => {
    const child = process._getActiveHandles().find((handle) => handle.constructor.name === 'ChildProcess' && handle.spawnargs?.includes('--owner-fd'));
    if (!child) throw new Error('original backend not found');
    child.kill();
  });
  const crashed = await waitStatus(restarted, (value) => value.backendExit !== null);
  assert.equal(crashed.backendExit.observation, 'original_process_exited');
  assert.equal(crashed.backendExit.runtimeSafety, 'unverified');
  assert.equal(crashed.phase, 'failed');
  assert.equal(crashed.shutdown, null);
  await application.evaluate(({ dialog }) => {
    dialog.showMessageBox = async (_owner, options) => {
      if (options.type !== 'warning' || options.buttons.length !== 2) throw new Error('missing crash warning');
      return { response: 1, checkboxChecked: false };
    };
  });
  await application.evaluate(({ app }) => app.quit());
  await application.waitForEvent('close', { timeout: 15_000 });
  application = undefined;
  console.log('Real Electron lifecycle passed: installed owner-v2 startup, read-only status, return before cancellation, SQLite-blocked bounded quit, same-intent retry, restart and explicit acknowledged original-root crash exit.');
} finally {
  if (locker && locker.exitCode === null && locker.signalCode === null) { locker.stdin.end(); await lockExit; }
  await application?.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); }).catch(() => undefined);
  await application?.close();
  assert.equal(path.dirname(profile), path.resolve(tmpdir()));
  assert.ok(path.basename(profile).startsWith('devflow-lifecycle-electron-'));
  await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
