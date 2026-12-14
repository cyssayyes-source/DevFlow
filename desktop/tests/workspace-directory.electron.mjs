import assert from 'node:assert/strict';
import { mkdtemp, mkdir, realpath, rm } from 'node:fs/promises';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const root = await mkdtemp(path.join(desktop, '.test-directory-electron-'));
const profile = path.join(root, 'profile');
const selected = path.join(root, 'selected');
await mkdir(selected);
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_RENDERER_URL;
let application;
async function selectFolder(page, pendingExpression, directory) {
  await page.waitForSelector('.app-native-dialog[open]', { timeout: 10_000 });
  await page.evaluate((selected) => {
    const input = document.querySelector('.app-picker-path');
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(input, selected);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  }, directory);
  await page.locator('.app-picker-go').click();
  await page.waitForFunction((selected) => document.querySelector('.app-picker-path')?.value === selected, directory, { timeout: 10_000 });
  await page.locator('.app-picker-choose').click();
  return page.evaluate((expression) => window[expression], pendingExpression);
}
try {
  application = await electron.launch({ executablePath: require('electron'),
    args: [desktop, `--user-data-dir=${profile}`], cwd: desktop, env, timeout: 30_000 });
  const page = await application.firstWindow();
  await page.waitForFunction(() => typeof window.devflowDesktop?.cancelWorkspaceDirectory === 'function');
  await page.evaluate(() => { window.pendingDirectory = window.devflowDesktop.selectWorkspaceDirectory(); });
  const first = await selectFolder(page, 'pendingDirectory', selected);
  assert.equal(first.path, await realpath(selected));
  assert.equal(first.name, 'selected');
  assert.match(first.selectionId, /^[a-f0-9-]{36}$/);
  await page.evaluate(() => window.devflowDesktop.cancelWorkspaceDirectory());
  await page.evaluate(() => { window.pendingDirectory = window.devflowDesktop.selectWorkspaceDirectory(); });
  const next = await selectFolder(page, 'pendingDirectory', selected);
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
  await other.close();

  await page.evaluate(() => {
    window.pendingDirectory = window.devflowDesktop.selectWorkspaceDirectory()
      .then(() => 'allowed', (error) => error.message);
  });
  await page.waitForSelector('.app-native-dialog[open]', { timeout: 10_000 });
  assert.equal(await page.evaluate(() => window.devflowDesktop.selectWorkspaceDirectory()), null);
  await page.evaluate(() => window.devflowDesktop.cancelWorkspaceDirectory());
  assert.equal(await page.evaluate(() => window.pendingDirectory), 'DIRECTORY_SELECTION_FAILED');

  await page.evaluate(() => { void window.devflowDesktop.selectWorkspaceDirectory().catch(() => undefined); });
  await page.waitForSelector('.app-native-dialog[open]', { timeout: 10_000 });
  await page.reload();
  await page.waitForFunction(() => typeof window.devflowDesktop?.selectWorkspaceDirectory === 'function');
  await page.waitForSelector('.wb-shell', { timeout: 20_000 });
  await page.evaluate(() => { window.pendingDirectory = window.devflowDesktop.selectWorkspaceDirectory(); });
  const afterNavigation = await selectFolder(page, 'pendingDirectory', selected);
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
  console.log('Electron directory selection passed: actual main/preload, in-app folder picker, opaque binding, foreign-window denial, cancellation and navigation.');
} finally {
  await application?.close();
  assert.equal(path.dirname(root), desktop);
  assert.ok(path.basename(root).startsWith('.test-directory-electron-'));
  await rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
