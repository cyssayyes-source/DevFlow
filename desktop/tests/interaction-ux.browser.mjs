import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { preview } from 'vite';
import { runActionState } from './run-actions-fixtures.mjs';

const require = createRequire(import.meta.url);
const desktop = fileURLToPath(new URL('../', import.meta.url));
const output = path.resolve(desktop, '../output/playwright');
const state = runActionState();
const workspace = { id: state.selection.workspaceId, name: 'DevFlow', canonical_root: 'D:\\Projects\\DevFlow', created_at: '2026-12-07T00:00:00Z' };
const secondWorkspace = { ...workspace, id: 'project_second', name: 'Another project', canonical_root: 'D:\\Projects\\Another' };
const session = { id: state.selection.sessionId, workspace_id: workspace.id, title: '整理项目的前端交互', created_at: workspace.created_at, archived_at: null, current_run: state.snapshot.run };
const secondSession = { ...session, id: 'session_second', workspace_id: secondWorkspace.id, title: '另一个项目的聊天', current_run: null };
let browser, server;
try {
  server = await preview({ root: desktop, preview: { host: '127.0.0.1', port: 0 } });
  const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
  browser = await chromium.launch({ headless: true, channel: process.env.DEVFLOW_BROWSER_CHANNEL || 'msedge' });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(({ state, workspace, secondWorkspace, session, secondSession }) => {
    const calls = [];
    const sessions = [session, secondSession];
    window.uxProbe = { calls };
    window.devflowDesktop = {
      getBackendStatus: async () => ({ phase: 'ready', capabilities: ['workbench.read', 'workbench.create', 'run.observe', 'run.control'], health: null, code: null, backendExit: null, shutdown: null }),
      listWorkspaces: async () => ({ ok: true, page: { items: [workspace, secondWorkspace], next_cursor: null } }),
      listSessions: async () => ({ ok: true, page: { items: sessions, next_cursor: null } }),
      createSession: async (request) => { calls.push(request); const value = { ...session, id: `session_created_${calls.length}`, workspace_id: request.workspaceId, title: request.title, current_run: null }; sessions.push(value); return { outcome: 'accepted', value }; },
      observeRun: (_selection, listener) => { queueMicrotask(() => listener({ kind: 'state', state })); return () => {}; },
      submitGuidance: async (request) => { calls.push(request); return { outcome: 'unknown', code: 'COMMAND_CHANNEL_UNAVAILABLE' }; },
      selectWorkspaceDirectory: async () => ({ name: 'New project', path: 'D:\\Projects\\New', selectionId: 'fixture_selection' }),
      cancelWorkspaceDirectory: async () => {},
      cancelProviderConnection: async () => {},
    };
  }, { state, workspace, secondWorkspace, session, secondSession });
  await page.goto(`http://127.0.0.1:${server.httpServer.address().port}`);
  await page.getByTestId('persistent-workbench').waitFor();
  await page.getByRole('button', { name: session.title, exact: true }).click();
  const composer = page.locator('.wb-session-composer');
  await composer.getByRole('textbox', { name: '补充要求', exact: true }).fill('保留现有后端接口，整理用户操作流程');
  assert.equal(await page.locator('.run-actions textarea').count(), 0);
  assert.equal(await page.locator('.wb-catalog-pages').count(), 0);
  assert.equal(await page.locator('.run-facts-tabs').isVisible(), false);
  assert.equal(await page.getByRole('button', { name: secondSession.title, exact: true }).isVisible(), true);
  await page.locator('.run-facts-diagnostics > summary').click();
  await page.getByRole('tab', { name: '概览', exact: true }).click();
  await page.getByRole('heading', { name: '预算', exact: true }).waitFor();
  await page.locator('.run-facts-diagnostics > summary').click();
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'interaction-workbench-desktop.png') });
  await composer.getByRole('button', { name: '发送补充要求', exact: true }).click();
  await composer.getByText('提交结果待确认，草稿已保留', { exact: true }).waitFor();
  assert.equal(await composer.getByRole('textbox').isDisabled(), true);
  await composer.getByRole('button', { name: '重试原请求', exact: true }).click();
  assert.deepEqual(await page.evaluate(() => window.uxProbe.calls[0]), await page.evaluate(() => window.uxProbe.calls[1]));
  await page.getByRole('button', { name: secondSession.title, exact: true }).click();
  await page.getByRole('textbox', { name: '任务说明', exact: true }).fill('另一份草稿');
  assert.match(await page.locator('.wb-sidebar-footer').innerText(), /Another/);
  await page.getByRole('button', { name: '新会话', exact: true }).click();
  await page.getByRole('heading', { name: '新会话', exact: true }).waitFor();
  assert.equal(await page.getByRole('dialog').count(), 0);
  assert.equal(await page.getByRole('textbox', { name: '任务说明', exact: true }).evaluate((node) => document.activeElement === node), true);
  await page.getByRole('searchbox', { name: '搜索当前列表', exact: true }).fill('另一个');
  assert.equal(await page.locator('.wb-chat-item').count(), 1);
  await page.getByRole('searchbox', { name: '搜索当前列表', exact: true }).fill('');
  await page.getByRole('button', { name: '设置', exact: true }).click();
  await page.getByLabel('显示名称').fill('UX user');
  await page.getByRole('button', { name: '供应商', exact: true }).click();
  await page.getByRole('button', { name: '继续编辑', exact: true }).click();
  assert.equal(await page.getByLabel('显示名称').inputValue(), 'UX user');
  await page.getByRole('button', { name: '供应商', exact: true }).click();
  await page.getByRole('button', { name: '保存并离开', exact: true }).click();
  await page.getByRole('button', { name: '添加供应商', exact: true }).click();
  assert.equal(await page.getByLabel('API Key', { exact: true }).isVisible(), true);
  assert.equal(await page.getByLabel('API 地址', { exact: true }).isVisible(), false);
  await page.getByLabel('供应商', { exact: true }).selectOption('openai-compatible');
  await page.getByLabel('API 地址', { exact: true }).waitFor();
  await page.getByRole('button', { name: '取消', exact: true }).click();
  await page.getByRole('button', { name: '通用', exact: true }).click();
  await page.getByLabel('显示名称').fill('Discard this');
  await page.getByRole('button', { name: '返回工作台', exact: true }).click();
  await page.getByRole('button', { name: '不保存', exact: true }).click();
  await page.getByRole('button', { name: '设置', exact: true }).click();
  assert.equal(await page.getByLabel('显示名称').inputValue(), 'UX user');
  await page.getByLabel('界面语言').selectOption('en');
  await page.getByRole('button', { name: '保存设置', exact: true }).click();
  await page.getByRole('button', { name: 'Back to workspace', exact: true }).click();
  await page.getByRole('button', { name: session.title, exact: true }).click();
  await composer.getByRole('button', { name: 'Retry original request', exact: true }).waitFor();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator('.wb-mobile-sidebar-close').click();
  const bounds = await composer.boundingBox();
  assert.ok(bounds.y >= 0 && bounds.y + bounds.height <= 844);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: path.join(output, 'interaction-workbench-mobile.png') });
  assert.deepEqual(errors, []);
  console.log('Interaction UX passed: one composer, exact unknown-request retry, cross-project chats, search, direct new chat, unsaved settings, advanced provider fields, i18n and viewport fit.');
} finally {
  await browser?.close();
  if (server) await new Promise((resolve) => server.httpServer.close(resolve));
}
