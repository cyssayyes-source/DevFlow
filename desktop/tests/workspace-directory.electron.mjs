import assert from 'node:assert/strict';
import { mkdtemp, mkdir, realpath, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const root = await mkdtemp(path.join(tmpdir(), 'devflow-directory-electron-'));
const profile = path.join(root, 'profile');
const selected = path.join(root, 'selected');
await mkdir(selected);
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_RENDERER_URL;
let application;
try {
  application = await electron.launch({ executablePath: require('electron'),
    args: [desktop, `--user-data-dir=${profile}`], cwd: desktop, env, timeout: 30_000 });
  const page = await application.firstWindow();
  await page.waitForFunction(() => typeof window.devflowDesktop?.cancelWorkspaceDirectory === 'function');
  await application.evaluate(({ dialog }, chosen) => {
    globalThis.directoryCalls = [];
    globalThis.directoryReply = { canceled: false, filePaths: [chosen] };
    dialog.showOpenDialog = async (_owner, options) => {
      globalThis.directoryCalls.push(options);
      return globalThis.directoryReply;
    };
  }, selected);
  const first = await page.evaluate(() => window.devflowDesktop.selectWorkspaceDirectory({ path: 'C:/forged' }));
  assert.equal(first.path, await realpath(selected));
  assert.equal(first.name, 'selected');
  assert.match(first.selectionId, /^[a-f0-9-]{36}$/);
  assert.deepEqual(await application.evaluate(() => globalThis.directoryCalls), [{ properties: ['openDirectory'] }]);
  await page.evaluate(() => window.devflowDesktop.cancelWorkspaceDirectory());
  const next = await page.evaluate(() => window.devflowDesktop.selectWorkspaceDirectory());
  assert.notEqual(next.selectionId, first.selectionId);

  await application.evaluate(async ({ BrowserWindow }, preload) => {
    const other = new BrowserWindow({ show: false,
      webPreferences: { preload, sandbox: true, contextIsolation: true, nodeIntegration: false } });
    await other.loadURL('devflow://app/');
  }, path.join(desktop, 'dist/electron/preload/index.cjs'));
  const other = application.windows().find((window) => window !== page);
  assert.ok(other);
  await other.waitForFunction(() => typeof window.devflowDesktop?.selectWorkspaceDirectory === 'function');
  const foreign = await other.evaluate(async () => {
    const errors = [];
    for (const action of ['selectWorkspaceDirectory', 'cancelWorkspaceDirectory']) {
      try { await window.devflowDesktop[action](); errors.push('allowed'); }
      catch (error) { errors.push(error.message); }
    }
    return errors;
  });
  assert.deepEqual(foreign, ['DIRECTORY_SELECTION_FAILED', 'DIRECTORY_SELECTION_FAILED']);
  assert.equal(await application.evaluate(() => globalThis.directoryCalls.length), 2);
  await other.close();

  await application.evaluate(({ dialog }) => {
    dialog.showOpenDialog = () => new Promise((resolve) => { globalThis.replyDirectory = resolve; });
  });
  await page.evaluate(() => {
    window.pendingDirectory = window.devflowDesktop.selectWorkspaceDirectory()
      .then(() => 'allowed', (error) => error.message);
  });
  assert.equal(await page.evaluate(() => window.devflowDesktop.selectWorkspaceDirectory()), null);
  await page.evaluate(() => window.devflowDesktop.cancelWorkspaceDirectory());
  await application.evaluate((_electron, chosen) => globalThis.replyDirectory({ canceled: false, filePaths: [chosen] }), selected);
  assert.equal(await page.evaluate(() => window.pendingDirectory), 'DIRECTORY_SELECTION_FAILED');

  await application.evaluate(() => { globalThis.replyDirectory = undefined; });
  await page.evaluate(() => { void window.devflowDesktop.selectWorkspaceDirectory().catch(() => undefined); });
  assert.equal(await application.evaluate(() => typeof globalThis.replyDirectory), 'function');
  await page.reload();
  await page.waitForFunction(() => typeof window.devflowDesktop?.selectWorkspaceDirectory === 'function');
  await application.evaluate((_electron, chosen) => globalThis.replyDirectory({ canceled: false, filePaths: [chosen] }), selected);
  await application.evaluate(({ dialog }, chosen) => {
    dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [chosen] });
  }, selected);
  const afterNavigation = await page.evaluate(() => window.devflowDesktop.selectWorkspaceDirectory());
  assert.equal(afterNavigation.path, first.path);
  assert.notEqual(afterNavigation.selectionId, next.selectionId);
  assert.equal(await page.evaluate(() => typeof window.require), 'undefined');
  await page.locator('.wb-shell').waitFor({ state: 'visible', timeout: 20_000 });
  await page.getByRole('button', { name: '添加工作区', exact: true }).first().click();
  await page.getByRole('button', { name: '选择文件夹', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('#workspace-name')?.value === 'selected');
  assert.equal(await page.locator('#workspace-directory').textContent(), first.path);
  const output = path.resolve(desktop, '../output/playwright');
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'workspace-directory-binding.png') });
  await page.getByRole('button', { name: '取消', exact: true }).click();
  console.log('Electron directory selection passed: actual main/preload, opaque binding, fixed dialog, foreign-window denial, cancellation, navigation and unchanged local dialog.');
} finally {
  await application?.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); }).catch(() => undefined);
  await application?.close();
  assert.equal(path.dirname(root), path.resolve(tmpdir()));
  assert.ok(path.basename(root).startsWith('devflow-directory-electron-'));
  await rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
