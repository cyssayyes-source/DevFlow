import assert from 'node:assert/strict';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { build, preview } from 'vite';
import { codec } from './human-interaction-fixtures.mjs';
import { runActionState } from './run-actions-fixtures.mjs';
import { run, status } from './generation-fixtures.mjs';
import { GenerationCodec } from '../dist/electron/main/backend/generationCodec.js';

const require = createRequire(import.meta.url), generationCodec = new GenerationCodec();
const desktop = fileURLToPath(new URL('../', import.meta.url));
const output = path.resolve(desktop, '../output/playwright');
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-generation-history-'));
const workspace = { id: 'workspace_one', name: 'Registered project', canonical_root: 'C:\\projects\\registered', created_at: '2026-12-07T00:00:00Z' };
const states = {};
for (const [id, sessionId, value] of [['run_current', 'session_one', 'running'], ['run_history', 'session_one', 'failed'], ['run_other', 'session_other', 'running']]) {
  const state = runActionState(value);
  Object.assign(state.selection, { runId: id, sessionId, workspaceId: workspace.id });
  Object.assign(state.snapshot.run, { id, session_id: sessionId, workspace_id: workspace.id, version: id === 'run_history' ? 77 : 5 });
  for (const message of state.snapshot.messages.items) { message.run_id = id; message.session_id = sessionId; }
  for (const input of state.snapshot.inputs.items) input.run_id = id;
  codec.validateResponse('getRun', 200, state.snapshot);
  states[id] = state;
}
const sessions = ['run_current', 'run_other'].map((id) => ({ id: states[id].selection.sessionId, workspace_id: workspace.id,
  title: id === 'run_current' ? 'Original conversation' : 'Other conversation', created_at: workspace.created_at, archived_at: null, current_run: states[id].snapshot.run }));
codec.validateResponse('listSessions', 200, { items: sessions, next_cursor: null });
const entry = (name) => ({ handle: `handle_${name}`, requestId: `request_${name}`, workspaceId: workspace.id,
  sessionId: 'session_one', outcome: 'unknown', status: { ...status(), intent: { ...status().intent, intent_id: `intent_${name}` } } });
let attempts = [entry('old'), entry('two'), entry('three'), entry('four'), { ...entry('missing'), status: null }, entry('original'),
  { ...entry('foreign'), sessionId: 'session_other' }];
const calls = [];
let server, browser, page;
const errors = [];
try {
  await build({ root: desktop, build: { outDir: temporary, emptyOutDir: false,
    rollupOptions: { input: path.join(desktop, 'tests/ui/generation-history.html') } } });
  server = await preview({ root: desktop, build: { outDir: temporary }, preview: { host: '127.0.0.1', port: 0 },
    plugins: [{ name: 'generation-history-fixture', configurePreviewServer(instance) {
      instance.middlewares.use('/__fixture', (_request, response) => {
        response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ workspace, sessions, states }));
      });
      instance.middlewares.use('/__history', (_request, response) => {
        calls.push({ operation: 'history' }); response.setHeader('Content-Type', 'application/json');
        response.end(JSON.stringify({ ok: true, value: { profiles: [], mutations: [], attempts } }));
      });
      instance.middlewares.use('/__resolve', async (request, response) => {
        try {
          const chunks = []; for await (const chunk of request) chunks.push(chunk);
          const { handle } = JSON.parse(Buffer.concat(chunks).toString()); calls.push({ operation: 'resolve', handle });
          assert.equal(handle, 'handle_original');
          const original = attempts.find((value) => value.handle === handle);
          const value = { ...original, outcome: 'observed', status: { ...original.status, state: 'consumed', run: { ...run(), id: 'run_history' },
            confirmable: false, authorization: 'active', confirmation_id: 'confirmation_original', credential_state: 'unavailable',
            worker_state: 'finished', execution: 'started', observation_id: 2 } };
          generationCodec.validate('GenerationStatus', value.status);
          attempts = attempts.map((item) => item.handle === handle ? value : item);
          response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ ok: true, value }));
        } catch (error) { errors.push(error.message); response.statusCode = 500; response.end('{}'); }
      });
    } }] });
  if (process.argv.includes('--serve')) {
    console.log(`Generation history fixture: http://127.0.0.1:${server.httpServer.address().port}/tests/ui/generation-history.html`);
    await new Promise((resolve) => { process.once('SIGINT', resolve); process.once('SIGTERM', resolve); });
  } else {
  const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
  browser = await chromium.launch({ channel: process.env.DEVFLOW_BROWSER_CHANNEL || 'msedge', headless: true });
  page = await browser.newPage({ viewport: { width: 1365, height: 1000 } });
  page.setDefaultTimeout(15_000);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/tests/ui/generation-history.html`);
  const select = async (id) => { await page.locator(`[data-session-id="${id}"]`).click(); };
  const panel = page.locator('.generation-history');
  const identity = async (id) => page.waitForFunction((value) => document.querySelector('.run-facts-identity code')?.textContent === value, id);
  const expand = async () => { if (!await panel.evaluate((element) => element.open)) await panel.locator('summary').click(); };
  await select('session_one'); await identity('run_current'); await expand();
  assert.equal(await panel.locator('[data-attempt-handle]').count(), 5);
  assert.equal(await panel.locator('[data-attempt-handle="handle_foreign"]').count(), 0);
  assert.equal(await panel.locator('[data-attempt-handle="handle_missing"] button').isDisabled(), true);
  const pages = panel.getByRole('navigation', { name: 'Send history pages' });
  await pages.getByRole('button', { name: 'Next page', exact: true }).click();
  assert.deepEqual(await panel.locator('[data-attempt-handle]').evaluateAll((items) => items.map((item) => item.dataset.attemptHandle)), ['handle_old']);
  await pages.getByRole('button', { name: 'Previous page', exact: true }).click();
  const original = panel.locator('[data-attempt-handle="handle_original"]');
  await original.getByRole('button', { name: 'Check original send result' }).click();
  await original.getByText('Task created', { exact: true }).waitFor();
  assert.deepEqual(calls.filter((item) => item.operation === 'resolve'), [{ operation: 'resolve', handle: 'handle_original' }]);
  await original.getByRole('button', { name: 'View created task' }).click(); await identity('run_history');
  assert.ok((await page.locator('.run-facts-header').textContent()).includes('Failed'));
  assert.ok((await page.locator('.run-facts-identity').textContent()).includes('77'));
  assert.equal(attempts.find((item) => item.handle === 'handle_original').status.run.status, 'queued');
  assert.equal(attempts.find((item) => item.handle === 'handle_original').status.run.version, 1);
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'generation-history-desktop.png'), fullPage: true });
  await panel.getByRole('button', { name: 'Return to current task' }).click(); await identity('run_current');
  await original.getByRole('button', { name: 'View created task' }).click(); await identity('run_history');
  await select('session_other'); await identity('run_other');
  assert.deepEqual(await panel.locator('[data-attempt-handle]').evaluateAll((items) => items.map((item) => item.dataset.attemptHandle)), ['handle_foreign']);
  await select('session_one'); await identity('run_current');
  await page.reload(); await select('session_one'); await identity('run_current'); await expand();
  await original.getByText('Task created', { exact: true }).waitFor();
  assert.equal(calls.filter((item) => item.operation === 'resolve').length, 1);
  await original.getByRole('button', { name: 'View created task' }).click(); await identity('run_history');
  await page.setViewportSize({ width: 375, height: 812 });
  await page.locator('.wb-mobile-sidebar-close').click();
  const checkLayout = async () => {
    const bounds = await panel.evaluate((element) => {
      const list = element.querySelector('.generation-history-list');
      const actions = [...element.querySelectorAll('.generation-history-actions')];
      return { width: innerWidth, document: document.documentElement.scrollWidth, panel: element.getBoundingClientRect().toJSON(),
        list: list.getBoundingClientRect().toJSON(), actions: actions.map((action) => action.getBoundingClientRect().toJSON()) };
    });
    assert.ok(bounds.document <= bounds.width);
    assert.ok(bounds.panel.left >= 0 && bounds.panel.right <= bounds.width && bounds.list.height <= 241);
    assert.ok(bounds.actions.every((rect) => rect.width === 64 && rect.right <= bounds.panel.right));
  };
  await checkLayout(); await page.screenshot({ path: path.join(output, 'generation-history-mobile.png'), fullPage: true });
  await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
  await checkLayout(); await page.screenshot({ path: path.join(output, 'generation-history-dark-mobile.png'), fullPage: true });
  await page.evaluate(() => { window.generationHistoryFixture.control.available = false; });
  await panel.getByText('Send history is offline', { exact: true }).waitFor();
  assert.equal(await original.getByRole('button', { name: 'Check original send result' }).isDisabled(), true);
  assert.equal(await panel.getByRole('button', { name: 'Refresh send history' }).isDisabled(), true);
  await original.getByText('Task created', { exact: true }).waitFor();
  const browserCalls = await page.evaluate(() => window.generationHistoryFixture.calls);
  assert.ok(browserCalls.some((item) => item.operation === 'observe' && item.value.runId === 'run_history'
    && item.value.workspaceId === 'workspace_one' && item.value.sessionId === 'session_one'));
  assert.ok(browserCalls.every((item) => ['resolve', 'observe'].includes(item.operation)));
  assert.deepEqual(errors, []);
  console.log('Generation history passed: original resolution, retained missing receipt, paging/session isolation, authoritative historical observation, return-current, reload without mutation, capability withdrawal and desktop/mobile/dark layout.');
  }
} catch (error) {
  await mkdir(output, { recursive: true });
  await page?.screenshot({ path: path.join(output, 'generation-history-failure.png') }).catch(() => undefined);
  throw error;
} finally {
  await browser?.close();
  if (server) await new Promise((resolve) => server.httpServer.close(resolve));
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  assert.ok(path.basename(temporary).startsWith('devflow-generation-history-'));
  await rm(temporary, { recursive: true, force: true });
}
