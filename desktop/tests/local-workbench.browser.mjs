import assert from 'node:assert/strict';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { build, preview } from 'vite';

const require = createRequire(import.meta.url);
const desktop = fileURLToPath(new URL('../', import.meta.url));
const output = path.resolve(desktop, '../output/playwright');
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-local-workbench-'));
const key = 'devflow.workbench.v1';
const corrupt = '{"version":1,"broken":true}';
const invalidNotice = '本地会话数据格式无效，原记录已保留；当前更改不会覆盖它。';
let server;
let browser;
let page;
const errors = [];
async function empty() {
  await page.locator('.wb-empty-state').waitFor();
  assert.equal(await page.locator('.wb-chat-item').count(), 0);
  assert.equal(await page.locator('.wb-project').count(), 0);
  assert.equal(await page.locator('.wb-assistant-message').count(), 0);
  assert.equal(await page.locator('.wb-composer').count(), 0);
  assert.equal(await page.locator('.resources-preview-link').count(), 0);
}
try {
  await build({ root: desktop, build: { outDir: temporary, emptyOutDir: false,
    rollupOptions: { input: path.join(desktop, 'tests/ui/local-workbench.html') } } });
  server = await preview({ root: desktop, build: { outDir: temporary }, preview: { host: '127.0.0.1', port: 0, strictPort: false } });
  const address = server.httpServer.address();
  const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
  browser = await chromium.launch({ headless: true, channel: process.env.DEVFLOW_BROWSER_CHANNEL || 'msedge' });
  page = await browser.newPage({ viewport: { width: 1365, height: 900 } });
  page.setDefaultTimeout(15_000);
  page.on('pageerror', (error) => errors.push(error.message));
  const url = `http://127.0.0.1:${address.port}/tests/ui/local-workbench.html`;
  await page.goto(url);
  await empty();
  assert.equal(await page.evaluate((key) => localStorage.getItem(key), key), null);
  await page.getByRole('button', { name: '账户信息', exact: true }).click();
  await page.getByRole('dialog').getByText('未选择工作区', { exact: true }).waitFor();
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: '设置', exact: true }).click();
  await page.getByLabel('显示名称', { exact: true }).fill('Fresh user');
  await page.getByLabel('界面语言', { exact: true }).selectOption('en');
  await page.getByRole('button', { name: '保存设置', exact: true }).click();
  await page.waitForFunction((key) => JSON.parse(localStorage.getItem(key) || 'null')?.settings.locale === 'en', key);
  await page.getByRole('button', { name: 'Back to workspace', exact: true }).click();
  await page.reload();
  await empty();
  const initial = await page.evaluate((key) => JSON.parse(localStorage.getItem(key)), key);
  assert.deepEqual(initial.workspaces, []);
  assert.deepEqual(initial.conversations, []);
  assert.equal(initial.activeConversationId, '');
  assert.equal(initial.settings.displayName, 'Fresh user');
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'local-workbench-empty-desktop.png') });
  await page.setViewportSize({ width: 375, height: 812 });
  await page.reload();
  await empty();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: path.join(output, 'local-workbench-empty-mobile.png') });
  await page.setViewportSize({ width: 1365, height: 900 });
  await page.reload();
  await page.evaluate(() => { window.devflowDesktop = {
    selectWorkspaceDirectory: async () => ({ name: 'Selected local project', path: 'C:\\selected\\local-project', selectionId: 'native_fixture' }),
    cancelWorkspaceDirectory: async () => undefined,
  }; });
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  await page.getByRole('button', { name: 'Choose folder', exact: true }).click();
  await page.getByRole('button', { name: 'Add', exact: true }).click();
  const draft = 'Only my local draft \u{1f600}';
  await page.getByRole('textbox', { name: 'Task description', exact: true }).fill(draft);
  await page.waitForFunction((key) => JSON.parse(localStorage.getItem(key) || 'null')?.conversations[0]?.draft.includes('Only my local'), key);
  await page.reload();
  assert.equal(await page.getByRole('textbox', { name: 'Task description', exact: true }).inputValue(), draft);
  assert.equal(await page.locator('.wb-project').count(), 1);
  assert.equal(await page.locator('.wb-chat-item').count(), 1);
  assert.equal(await page.locator('.resources-preview-link').count(), 0);

  const legacy = await page.evaluate((key) => {
    const fixture = window.localWorkbenchFixture;
    fixture.settings.locale = 'en';
    fixture.conversations[0].draft = 'Existing legacy draft';
    const serialized = JSON.stringify(fixture);
    localStorage.setItem(key, serialized);
    return serialized;
  }, key);
  await page.reload();
  await page.getByRole('heading', { name: '\u4f18\u5316\u542f\u52a8\u52a8\u753b\u7684\u7ed8\u5236\u6027\u80fd', exact: true }).waitFor();
  assert.equal(await page.locator('.wb-chat-item').count(), 2);
  assert.equal(await page.locator('.resources-preview-link').count(), 1);
  assert.equal(await page.getByRole('textbox', { name: 'Task description', exact: true }).inputValue(), 'Existing legacy draft');
  assert.equal(await page.evaluate((key) => localStorage.getItem(key), key), legacy);

  await page.evaluate(({ key, corrupt }) => localStorage.setItem(key, corrupt), { key, corrupt });
  await page.reload();
  await empty();
  await page.getByRole('alert').getByText(invalidNotice, { exact: true }).waitFor();
  await page.getByRole('button', { name: '设置', exact: true }).click();
  await page.getByRole('alert').getByText(invalidNotice, { exact: true }).waitFor();
  await page.getByLabel('显示名称', { exact: true }).fill('Memory only');
  await page.getByRole('button', { name: '保存设置', exact: true }).click();
  await page.getByText('设置仅保留在本次会话中', { exact: true }).waitFor();
  await page.getByRole('button', { name: '返回工作台', exact: true }).click();
  await page.reload();
  await empty();
  assert.equal(await page.evaluate((key) => localStorage.getItem(key), key), corrupt);

  // The same original-data warning must survive switching into the persistent view.
  await page.addInitScript(() => { window.devflowDesktop = {
    getBackendStatus: async () => ({ phase: 'ready', health: 'healthy', capabilities: ['workbench.read'], code: null, backendExit: null, shutdown: null }),
    listWorkspaces: async () => ({ ok: true, page: { items: [], next_cursor: null } }),
    listSessions: async () => ({ ok: true, page: { items: [], next_cursor: null } }),
  }; });
  await page.reload();
  await page.getByTestId('persistent-workbench').waitFor();
  await page.getByRole('alert').getByText(invalidNotice, { exact: true }).waitFor();
  await page.getByRole('button', { name: '设置', exact: true }).click();
  await page.getByRole('alert').getByText(invalidNotice, { exact: true }).waitFor();
  assert.equal(await page.evaluate((key) => localStorage.getItem(key), key), corrupt);

  const unreadable = await browser.newPage({ viewport: { width: 1365, height: 900 } });
  unreadable.on('pageerror', (error) => errors.push(error.message));
  await unreadable.addInitScript(() => {
    const read = Storage.prototype.getItem;
    const write = Storage.prototype.setItem;
    window.localWriteAttempts = 0;
    Storage.prototype.getItem = function(key) { if (key === 'devflow.workbench.v1') throw new Error('storage unavailable'); return read.call(this, key); };
    Storage.prototype.setItem = function(key, value) { if (key === 'devflow.workbench.v1') window.localWriteAttempts++; return write.call(this, key, value); };
  });
  await unreadable.goto(url);
  await unreadable.getByRole('alert').waitFor();
  assert.equal(await unreadable.locator('.wb-chat-item').count(), 0);
  await unreadable.getByRole('button', { name: '设置', exact: true }).click();
  await unreadable.getByLabel('显示名称', { exact: true }).fill('Ephemeral user');
  await unreadable.getByRole('button', { name: '保存设置', exact: true }).click();
  await unreadable.getByText('设置仅保留在本次会话中', { exact: true }).waitFor();
  await unreadable.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide')));
  assert.equal(await unreadable.evaluate(() => window.localWriteAttempts), 0);
  await unreadable.goto(url);
  await unreadable.getByRole('alert').waitFor();
  assert.equal(await unreadable.evaluate(() => window.localWriteAttempts), 0);
  assert.deepEqual(errors, []);
  console.log('Local workbench passed: empty initial state, settings-only persistence, optional workspace account, explicit first workspace and draft, unchanged legacy records, no invented artifacts, corrupt/unreadable storage preservation, persistent-view warnings, desktop/mobile.');
} catch (error) {
  await mkdir(output, { recursive: true });
  await page?.screenshot({ path: path.join(output, 'local-workbench-failure.png') }).catch(() => undefined);
  throw error;
} finally {
  await browser?.close();
  if (server) await new Promise((resolve) => server.httpServer.close(resolve));
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  assert.ok(path.basename(temporary).startsWith('devflow-local-workbench-'));
  await rm(temporary, { recursive: true, force: true });
}
