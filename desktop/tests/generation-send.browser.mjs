import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { build, preview } from 'vite';
import { record } from './logical-profile-fixtures.mjs';
import { status, run } from './generation-fixtures.mjs';
import { runActionState } from './run-actions-fixtures.mjs';
import { fixtures } from './logical-observation-fixtures.mjs';
import { LogicalObservationCodec } from '../dist/electron/main/backend/logicalObservationCodec.js';
import { LogicalProfilesCodec } from '../dist/electron/main/backend/profilesCodec.js';
import { LogicalGenerationCodec } from '../dist/electron/main/backend/generationCodec.js';

const require = createRequire(import.meta.url), desktop = fileURLToPath(new URL('../', import.meta.url));
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-single-send-'));
const output = path.resolve(desktop, '../output/playwright');
const workspace = { id: 'workspace_one', name: 'Registered project', canonical_root: 'C:\\projects\\original', created_at: '2026-12-08T00:00:00Z' };
const sessions = ['one', 'two', 'three', 'four'].map((value) => ({ id: `session_${value}`, workspace_id: workspace.id,
  title: `Conversation ${value}`, created_at: workspace.created_at, archived_at: null, current_run: null }));
const providers = [{ id: 'settings_openai', name: 'OpenAI', providerType: 'openai', protocol: 'openai-compatible',
  baseUrl: 'https://provider.example/v1', credentialEnv: '', credentialRef: '15544ddc-c70a-4d56-914a-4fa975c917fb', models: ['model_one'], enabled: true }];
const profiles = [], mutations = [], attempts = [], calls = [], errors = [], states = new Map();
let selected = null, serial = 0, pageSize = 100, server, browser, page;
const proposal = (input) => ({ configId: 'config_one', providerId: input.providerId, endpoint: input.endpoint,
  modelId: input.modelId, credential: input.credential, thinking: input.thinking, streaming: input.streaming });
const consumed = (entry) => {
  const value = { ...run(), id: `run_${entry.requestId}`, session_id: entry.sessionId };
  entry.outcome = 'observed'; entry.status = { ...entry.status, state: 'consumed', confirmable: false, run: value, credential_state: 'installed',
    authorization: 'active', confirmation_id: `confirmation_${entry.requestId}`, worker_state: 'finished', execution: 'started', observation_id: 2 };
  new LogicalGenerationCodec().validate('GenerationStatus', entry.status);
  const state = runActionState('running');
  Object.assign(state.selection, { runId: value.id, sessionId: value.session_id, workspaceId: value.workspace_id });
  Object.assign(state.snapshot.run, { id: value.id, session_id: value.session_id, workspace_id: value.workspace_id,
    provider_id: value.provider_id, model_id: value.model_id, api_profile: value.api_profile });
  for (const message of state.snapshot.messages.items) Object.assign(message, { run_id: value.id, session_id: value.session_id });
  if (process.argv.includes('--conversation')) {
    const original = state.snapshot.messages.items[0];
    state.snapshot.messages.items = [
      { ...original, id: `${value.id}_user`, role: 'user', status: 'final', source_model_step_id: null, source_attempt_id: null, usage_class: 'process', content: entry.originalText, content_offset: [...entry.originalText].length },
      { ...original, id: `${value.id}_internal`, role: 'assistant', usage_class: 'process', content: 'INTERNAL_PLANNER_DECISION', content_offset: 25 },
    ];
    state.snapshot.messages.next_cursor = null;
  }
  for (const input of state.snapshot.inputs.items) input.run_id = value.id;
  delete state.snapshot.budget;
  Object.assign(state.snapshot, { contract_version: 'logical-observation.v1', accounting: { ...structuredClone(fixtures.snapshot.accounting), run_id: value.id } });
  new LogicalObservationCodec().validateResponse('getRun', 200, state.snapshot);
  states.set(value.id, state); sessions.find((item) => item.id === entry.sessionId).current_run = state.snapshot.run;
  return entry;
};
const responseFor = (operation, value, mode) => {
  calls.push({ operation, value });
  if (operation === 'messages') {
    const items = [...states.values()].filter((state) => state.selection.sessionId === value.sessionId).flatMap((state) => state.snapshot.messages.items);
    return { ok: true, page: { items, next_cursor: null } };
  }
  if (operation === 'run-snapshot') {
    const state = states.get(value.runId);
    assert.equal(state.selection.sessionId, value.sessionId); assert.equal(state.selection.workspaceId, value.workspaceId);
    return { ok: true, snapshot: state.snapshot };
  }
  if (operation === 'sessions') {
    const offset = value?.cursor ? Number(value.cursor) : 0;
    return { ok: true, page: { items: sessions.slice(offset, offset + pageSize), next_cursor: offset + pageSize < sessions.length ? String(offset + pageSize) : null } };
  }
  if (operation === 'finish') {
    const session = sessions.find((item) => item.id === value), state = states.get(session.current_run.id);
    const terminal = runActionState('succeeded');
    terminal.selection = structuredClone(state.selection);
    Object.assign(terminal.snapshot.run, state.snapshot.run, { status: 'succeeded', version: state.snapshot.run.version + 1,
      finished_at: '2026-12-08T00:02:00Z', result_message_id: 'message_formal_result' });
    for (const message of terminal.snapshot.messages.items) Object.assign(message, { run_id: session.current_run.id, session_id: session.id });
    if (process.argv.includes('--conversation')) terminal.snapshot.messages = structuredClone(state.snapshot.messages);
    if (process.argv.includes('--sources') || process.argv.includes('--conversation')) {
      const content = 'Original completed result with Unicode \u{1f600} and <script>literal markup</script>.'
        + (process.argv.includes('--conversation') ? '\n\n**Confirmed answer**\n\n```python\nprint("safe")\n```\n\n![Remote image](https://example.invalid/not-loaded.png)\n\n[Unsafe](javascript:alert(1))' : '');
      const result = { ...terminal.snapshot.messages.items[0], id: `${session.current_run.id}_result`, role: 'assistant', status: 'final',
        usage_class: 'run_result', source_input_entry_id: null, content, content_offset: [...content].length };
      terminal.snapshot.messages.items.push(result);
      terminal.snapshot.run.result_message_id = result.id;
      terminal.snapshot.messages.next_cursor = null;
    }
    for (const input of terminal.snapshot.inputs.items) input.run_id = session.current_run.id;
    delete terminal.snapshot.budget;
    Object.assign(terminal.snapshot, { contract_version: 'logical-observation.v1', accounting: state.snapshot.accounting });
    new LogicalObservationCodec().validateResponse('getRun', 200, terminal.snapshot);
    states.set(session.current_run.id, terminal); session.current_run = terminal.snapshot.run;
    return { ok: true, value: null };
  }
  if (operation === 'paginate') { pageSize = 2; return { ok: true, value: null }; }
  if (operation === 'terminal-status') {
    const state = states.get(sessions.find((item) => item.id === value.sessionId).current_run.id);
    state.snapshot.run.status = value.status; state.snapshot.run.version++;
    if (value.status === 'failed') state.snapshot.run.error_summary = 'Confirmed provider failure';
    return { ok: true };
  }
  if (operation === 'grow-result') {
    const state = states.get(sessions.find((item) => item.id === value).current_run.id);
    const result = state.snapshot.messages.items.find((item) => item.id === state.snapshot.run.result_message_id);
    result.content += '\nConfirmed result line.'.repeat(120); result.content_offset = [...result.content].length;
    result.version++; state.snapshot.run.version++;
    return { ok: true };
  }
  if (operation === 'block-observation') {
    const state = states.get(value.runId); state.connection = 'blocked'; state.stale = true; state.error = value.error;
    return { ok: true, value: null };
  }
  if (operation === 'retry-observation') {
    const state = states.get(value.runId);
    assert.deepEqual(value, state.selection); assert.equal(state.connection, 'blocked'); assert.equal(state.error, 'BACKEND_NETWORK_ERROR');
    state.connection = 'streaming'; state.stale = false; state.error = null;
    return { ok: true };
  }
  if (operation === 'observe') {
    const state = structuredClone(states.get(value.runId));
    if (process.argv.includes('--conversation') && value.runId === states.keys().next().value && state.snapshot.run.result_message_id) {
      state.snapshot.messages.items = state.snapshot.messages.items.filter((message) => message.usage_class !== 'run_result');
      state.snapshot.messages.next_cursor = 'formal_result_outside_snapshot';
    }
    return { kind: 'state', state };
  }
  if (operation === 'invalidate') { selected = null; return { ok: true, value: null }; }
  if (operation === 'history') return { ok: true, value: { profiles, mutations, attempts } };
  if (operation === 'inspect') return { ok: true, value: { proposal: proposal(value), current: profiles[0]?.record ?? null, selectionMode: 'current_on_prepare' } };
  if (operation === 'register') {
    assert.equal(profiles.length, 0);
    const item = record(); Object.assign(item.proposal, { thinking: value.thinking, streaming: value.streaming });
    new LogicalProfilesCodec().validate('ProfileRecord', item);
    profiles.push({ record: item, credential: value.credential });
    const mutation = { requestId: value.requestId, configId: value.configId, handle: 'mutation_one', outcome: 'observed', code: null };
    mutations.push(mutation); return { ok: true, value: mutation };
  }
  if (operation === 'select') { selected = { ...value, selectionId: `selection_${++serial}` }; return { ok: true, value: { selectionId: selected.selectionId } }; }
  if (operation === 'send') {
    assert.equal(value.selectionId, selected.selectionId); assert.equal(value.maxLoops, 7); assert.equal('budget' in value, false);
    const entry = { requestId: value.requestId, originalText: value.text, handle: `handle_${value.requestId}`, workspaceId: selected.workspaceId,
      sessionId: selected.sessionId, outcome: 'unknown', status: { ...status(), intent: { ...status().intent, intent_id: `intent_${value.requestId}` } } };
    attempts.push(entry);
    return { ok: true, value: mode === 'unknown' ? entry : consumed(entry) };
  }
  assert.equal(operation, 'resolve'); const entry = attempts.find((item) => item.handle === value); assert.ok(entry);
  return { ok: true, value: consumed(entry) };
};
if (process.argv.includes('--serve') && (process.argv.includes('--sources') || process.argv.includes('--reconnect'))) {
  attempts.push(consumed({ requestId: 'preview_context', handle: 'handle_preview_context', workspaceId: workspace.id,
    sessionId: sessions[0].id, outcome: 'unknown', status: status() }));
  if (process.argv.includes('--sources')) responseFor('finish', sessions[0].id);
  else responseFor('block-observation', { runId: sessions[0].current_run.id, error: 'BACKEND_NETWORK_ERROR' });
}
try {
  await build({ root: desktop, build: { outDir: temporary, emptyOutDir: false,
    rollupOptions: { input: path.join(desktop, 'tests/ui/generation-send.html') } } });
  server = await preview({ root: desktop, build: { outDir: temporary }, preview: { host: '127.0.0.1', port: 0 }, plugins: [{
    name: 'single-send-fixture', configurePreviewServer(instance) {
      instance.middlewares.use('/__fixture', (_request, response) => { response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ workspace, providers })); });
      instance.middlewares.use('/__send', async (request, response) => {
        try { const chunks = []; for await (const chunk of request) chunks.push(chunk);
          const { operation, value, mode } = JSON.parse(Buffer.concat(chunks).toString());
          response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify(responseFor(operation, value, mode)));
        } catch (error) { errors.push(error.message); response.statusCode = 500; response.end('{}'); }
      });
    },
  }] });
  const url = `http://127.0.0.1:${server.httpServer.address().port}/tests/ui/generation-send.html?profiles=${process.argv.includes('--legacy-profiles') ? 'v2' : 'v3'}`;
  if (process.argv.includes('--serve')) {
    console.log(`Single Send fixture: ${url}`);
    await new Promise((resolve) => { process.once('SIGINT', resolve); process.once('SIGTERM', resolve); });
  } else {
    const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
    browser = await chromium.launch({ channel: process.env.DEVFLOW_BROWSER_CHANNEL || 'msedge', headless: true });
    page = await browser.newPage({ viewport: { width: 1365, height: 1000 } });
    page.setDefaultTimeout(10_000); page.on('pageerror', (error) => errors.push(error.message));
    const choose = (name) => page.getByRole('button', { name: `Conversation ${name}`, exact: true }).click();
    const send = () => page.getByRole('button', { name: 'Send', exact: true });
    const input = () => page.getByRole('textbox', { name: 'Task description', exact: true });
    const mode = (value) => page.evaluate((selectedMode) => { window.generationSendFixture.control.mode = selectedMode; }, value);
    const count = () => calls.filter((item) => item.operation === 'send').length;
    await page.goto(url); await choose('one'); await input().fill('Original task');
    await choose('one'); assert.equal(await send().isEnabled(), true, 'Reselecting the same chat must retain the current generation context');
    if (process.argv.includes('--conversation')) await mode('held');
    await send().click();
    if (process.argv.includes('--conversation')) {
      await page.waitForFunction(() => window.generationSendFixture.control.held);
      await page.getByTestId('pending-conversation-turn').getByText('Original task', { exact: true }).waitFor();
      await page.evaluate(() => window.generationSendFixture.control.release());
    }
    await page.getByRole('textbox', { name: 'Follow-up message', exact: true }).waitFor();
    assert.equal(count(), 1); assert.equal(calls.filter((item) => item.operation === 'register').length, 1);
    assert.equal(await page.evaluate(() => localStorage.getItem('devflow.workbench.server-drafts.v1')?.includes('Original task') ?? false), false);
    if (process.argv.includes('--conversation')) {
      const perform = (operation, value) => page.evaluate(({ operation, value }) => fetch('/__send', { method: 'POST', body: JSON.stringify({ operation, value }) }), { operation, value });
      const refresh = () => page.evaluate(() => window.generationSendFixture.control.refreshRun());
      const timeline = page.locator('.conversation-timeline');
      assert.equal(await timeline.getByText('INTERNAL_PLANNER_DECISION', { exact: true }).count(), 0);
      await perform('finish', 'session_one'); await refresh(); await input().waitFor();
      await timeline.getByRole('article', { name: 'Formal result', exact: true }).waitFor();
      assert.equal(await timeline.locator('strong').getByText('Confirmed answer', { exact: true }).count(), 1);
      assert.equal(await timeline.locator('code .hljs-string').count(), 1);
      assert.equal(await timeline.locator('script, img, a[href^="javascript:"]').count(), 0);
      await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
      await timeline.getByRole('button', { name: 'Copy code', exact: true }).click();
      assert.equal((await page.evaluate(() => navigator.clipboard.readText())).replaceAll('\r\n', '\n'), 'print("safe")\n');
      await page.locator('.wb-chat-header').getByRole('button', { name: 'Task details', exact: true }).click();
      const inspector = page.getByRole('complementary', { name: 'Task details', exact: true });
      await inspector.waitFor();
      assert.equal(await timeline.getByText('Original task', { exact: true }).isVisible(), true);
      await inspector.getByRole('tab', { name: 'Diagnostics', exact: true }).click();
      assert.equal(await timeline.getByRole('article', { name: 'Formal result', exact: true }).isVisible(), true);
      await mkdir(output, { recursive: true }); await page.screenshot({ path: path.join(output, 'conversation-details-desktop.png') });
      await page.keyboard.press('Escape'); await inspector.waitFor({ state: 'detached' });
      assert.equal(await page.locator('.wb-chat-header').getByRole('button', { name: 'Task details', exact: true }).evaluate((element) => document.activeElement === element), true);
      await mode('success'); await input().fill('Second consecutive turn'); await send().click();
      await page.getByRole('textbox', { name: 'Follow-up message', exact: true }).waitFor();
      await perform('finish', 'session_one'); await refresh(); await input().waitFor();
      assert.equal(await timeline.getByRole('article', { name: 'Formal result', exact: true }).count(), 2);
      assert.equal(await timeline.getByText('Original task', { exact: true }).count(), 1);
      await page.reload(); await choose('one');
      await page.waitForFunction(() => document.querySelectorAll('.conversation-timeline .run-chat-message.is-assistant').length === 2);
      assert.equal(await timeline.getByText('Second consecutive turn', { exact: true }).isVisible(), true);
      await perform('terminal-status', { sessionId: 'session_one', status: 'failed' }); await refresh();
      await timeline.getByText('This turn failed', { exact: false }).waitFor();
      await perform('terminal-status', { sessionId: 'session_one', status: 'cancelled' }); await refresh();
      await timeline.getByText('This turn was cancelled', { exact: true }).waitFor();
      await page.setViewportSize({ width: 390, height: 844 });
      await page.getByRole('complementary', { name: 'Projects and chats' }).getByRole('button', { name: 'Close navigation', exact: true }).click();
      await page.locator('.wb-chat-header').getByRole('button', { name: 'Task details', exact: true }).click();
      await inspector.waitFor(); assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.screenshot({ path: path.join(output, 'conversation-details-mobile.png') });
      await page.keyboard.press('Escape');
      assert.equal(await timeline.getByText('Second consecutive turn', { exact: true }).isVisible(), true);
      await page.setViewportSize({ width: 1365, height: 1000 });
      await perform('grow-result', 'session_one'); await refresh();
      await page.waitForFunction(() => { const element = document.querySelector('.wb-conversation-scroll'); return element.scrollHeight - element.scrollTop - element.clientHeight < 48; });
      await page.locator('.wb-conversation-scroll').evaluate((element) => { element.scrollTop = 160; });
      await page.waitForFunction(() => document.querySelector('.wb-conversation-scroll').scrollTop === 160);
      await perform('grow-result', 'session_one'); await refresh();
      await page.waitForFunction(() => document.querySelectorAll('.conversation-timeline .run-chat-message.is-assistant .conversation-body')[1].textContent.split('Confirmed result line.').length > 200);
      assert.equal(await page.locator('.wb-conversation-scroll').evaluate((element) => element.scrollTop), 160);
      await page.getByRole('button', { name: 'Toggle sidebar', exact: true }).click();
      await choose('two'); await choose('one');
      await page.waitForFunction(() => document.querySelector('.wb-conversation-scroll').scrollTop === 160);
      assert.equal(count(), 2); assert.deepEqual(errors, []);
      console.log('Conversation browser passed: immediate pending, formal-only replies, two turns across reload, details preserve chat, failure/cancellation, desktop/mobile, focus restoration and per-session scroll.');
    } else if (process.argv.includes('--reconnect')) {
      const original = sessions[0].current_run.id;
      const block = async (error) => {
        await page.evaluate(({ runId, error }) => fetch('/__send', { method: 'POST', body: JSON.stringify({ operation: 'block-observation', value: { runId, error } }) }), { runId: original, error });
        await page.evaluate(() => window.generationSendFixture.control.refreshRun());
      };
      await block('BACKEND_NETWORK_ERROR');
      const reconnect = () => page.getByRole('button', { name: 'Reconnect task records', exact: true });
      await reconnect().waitFor();
      assert.equal(await reconnect().count(), 1);
      await mkdir(output, { recursive: true });
      await page.screenshot({ path: path.join(output, 'run-reconnect-desktop.png') });
      await reconnect().click(); await reconnect().waitFor({ state: 'detached' });
      assert.equal(count(), 1);
      assert.equal(calls.filter((item) => item.operation === 'retry-observation').length, 1);
      await block('BACKEND_INVALID_RESPONSE');
      assert.equal(await reconnect().count(), 0);
      await block('BACKEND_NETWORK_ERROR');
      await page.setViewportSize({ width: 390, height: 844 });
      await page.getByRole('complementary', { name: 'Projects and chats' }).getByRole('button', { name: 'Close navigation', exact: true }).click();
      await reconnect().waitFor();
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.screenshot({ path: path.join(output, 'run-reconnect-mobile.png') });
      await reconnect().click(); await reconnect().waitFor({ state: 'detached' });
      assert.equal(count(), 1); assert.deepEqual(errors, []);
      console.log('Task observation reconnect passed: original read only, protocol refusal, desktop/mobile.');
    } else if (process.argv.includes('--sources')) {
      await page.evaluate(() => fetch('/__send', { method: 'POST', body: JSON.stringify({ operation: 'finish', value: 'session_one' }) }));
      await page.evaluate(() => window.generationSendFixture.control.refreshRun());
      await input().waitFor();
      const result = () => page.getByRole('article', { name: 'Formal result', exact: true }).last();
      await result().getByRole('checkbox', { name: 'Use in next task', exact: true }).check();
      const originalSource = sessions[0].current_run.result_message_id;
      await choose('two');
      await page.getByRole('button', { name: 'Context messages', exact: true }).click();
      await page.getByText('No context messages selected', { exact: true }).waitFor();
      await page.keyboard.press('Escape'); await choose('one');
      assert.equal(await result().getByRole('checkbox').isChecked(), true);
      await page.reload(); await choose('one');
      assert.equal(await result().getByRole('checkbox').isChecked(), true);
      await page.getByRole('button', { name: 'Context messages', exact: true }).click();
      await page.getByRole('dialog', { name: 'Context messages', exact: true }).getByText('Original completed result', { exact: false }).waitFor();
      await mkdir(output, { recursive: true }); await page.screenshot({ path: path.join(output, 'message-sources-desktop.png') });
      await page.keyboard.press('Escape');
      await mode('unknown'); await input().fill('Continue using the selected result'); await send().click();
      await page.locator('.wb-composer-meta').getByText('Send result unverified', { exact: true }).waitFor();
      assert.deepEqual(calls.filter((item) => item.operation === 'send').at(-1).value.sourceMessageIds, [originalSource]);
      assert.equal(await result().getByRole('checkbox').isDisabled(), true);
      await page.setViewportSize({ width: 390, height: 844 });
      await page.getByRole('complementary', { name: 'Projects and chats', exact: true })
        .getByRole('button', { name: 'Close navigation', exact: true }).click();
      await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
      await page.getByRole('button', { name: 'Context messages', exact: true }).click();
      const panel = page.getByRole('dialog', { name: 'Context messages', exact: true });
      assert.equal(await panel.getByRole('button', { name: 'Remove context message', exact: true }).isDisabled(), true);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      await page.screenshot({ path: path.join(output, 'message-sources-mobile.png') });
      await page.keyboard.press('Escape'); await page.setViewportSize({ width: 1365, height: 1000 });
      await page.reload(); await choose('one');
      await page.locator('.wb-composer-receipt').getByRole('button', { name: 'Check original send result', exact: true }).click();
      await page.getByRole('textbox', { name: 'Follow-up message', exact: true }).waitFor();
      assert.equal(count(), 2);
      const stored = await page.evaluate(() => JSON.parse(localStorage.getItem('devflow.workbench.message-sources.v1')));
      assert.deepEqual(stored[0].messages.map((item) => item.id), [originalSource], 'Reloaded receipt cannot invent original selected sources');
      await page.evaluate(() => fetch('/__send', { method: 'POST', body: JSON.stringify({ operation: 'finish', value: 'session_one' }) }));
      await page.evaluate(() => window.generationSendFixture.control.refreshRun()); await input().waitFor();
      await page.getByRole('button', { name: 'Context messages', exact: true }).click();
      await page.getByRole('button', { name: 'Remove context message', exact: true }).click();
      await page.getByText('No context messages selected', { exact: true }).waitFor(); await page.keyboard.press('Escape');
      await result().getByRole('checkbox').check(); await input().fill('Use the newer result'); await mode('success'); await send().click();
      await page.getByRole('textbox', { name: 'Follow-up message', exact: true }).waitFor();
      assert.equal(count(), 3);
      assert.deepEqual(await page.evaluate(() => JSON.parse(localStorage.getItem('devflow.workbench.message-sources.v1'))), []);
      await page.evaluate(() => fetch('/__send', { method: 'POST', body: JSON.stringify({ operation: 'finish', value: 'session_one' }) }));
      await page.evaluate(() => localStorage.setItem('devflow.workbench.message-sources.v1', '{"broken":true}'));
      await page.reload(); await choose('one'); await input().fill('Keep draft with unreadable context');
      assert.equal(await send().isDisabled(), true);
      await page.getByRole('button', { name: 'Clear selection', exact: true }).click();
      await page.waitForFunction(() => !document.querySelector('button.wb-send')?.disabled);
      assert.equal(await input().inputValue(), 'Keep draft with unreadable context'); assert.equal(count(), 3);
      await page.evaluate(() => { const key = 'devflow.workbench.v1', data = JSON.parse(localStorage.getItem(key));
        data.settings.locale = 'zh-CN'; localStorage.setItem(key, JSON.stringify(data)); });
      await page.reload(); await choose('one');
      await page.getByRole('checkbox', { name: '用于下一任务', exact: true }).last().check();
      await page.getByRole('button', { name: '上下文消息', exact: true }).click();
      await page.getByRole('dialog', { name: '上下文消息', exact: true }).getByText('已选 1 条上下文消息', { exact: true }).waitFor();
      await page.screenshot({ path: path.join(output, 'message-sources-chinese.png') });
      assert.deepEqual(errors, []);
      console.log('Message source browser passed: explicit selection, per-session reload, exact Send, unknown locking and original resolve; desktop/mobile.');
    } else {
    await choose('two'); await mode('unknown'); await input().fill('Retained task'); await send().click();
    await page.locator('.wb-composer-meta').getByText('Send result unverified', { exact: true }).waitFor();
    assert.equal(await input().inputValue(), 'Retained task'); assert.equal(await send().isDisabled(), true); assert.equal(count(), 2);
    await mkdir(output, { recursive: true }); await page.screenshot({ path: path.join(output, 'single-send-unknown-desktop.png') });
    await page.setViewportSize({ width: 390, height: 844 }); await choose('two');
    await page.locator('.wb-composer-meta').getByText('Send result unverified', { exact: true }).waitFor();
    await page.screenshot({ path: path.join(output, 'single-send-unknown-mobile.png') });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.setViewportSize({ width: 1365, height: 1000 });
    await page.reload(); await choose('two'); assert.equal(await input().inputValue(), 'Retained task');
    await page.locator('.wb-composer-receipt').getByRole('button', { name: 'Check original send result', exact: true }).click();
    await page.getByRole('textbox', { name: 'Follow-up message', exact: true }).waitFor();
    assert.equal(count(), 2);
    assert.equal(await page.evaluate(() => localStorage.getItem('devflow.workbench.server-drafts.v1')?.includes('Retained task')), true, 'Restored history cannot manufacture the original sent text');
    await choose('three'); await mode('held'); await input().fill('Original before edit'); await send().click();
    await page.waitForFunction(() => window.generationSendFixture.control.held);
    await input().fill('Newer draft');
    await page.evaluate(() => window.generationSendFixture.control.release());
    await page.getByRole('textbox', { name: 'Follow-up message', exact: true }).waitFor();
    assert.equal(count(), 3);
    await choose('four'); await input().fill('Leave this draft'); await send().click();
    await page.waitForFunction(() => window.generationSendFixture.control.held);
    await choose('two'); await page.evaluate(() => window.generationSendFixture.control.release());
    await page.waitForFunction(() => !window.generationSendFixture.control.held);
    assert.equal(await page.locator('.wb-chat-header h1').innerText(), 'Conversation two');
    assert.equal(count(), 4); await choose('three');
    const stored = await page.evaluate(() => JSON.parse(localStorage.getItem('devflow.workbench.server-drafts.v1') || '[]'));
    assert.ok(JSON.stringify(stored).includes('Newer draft')); assert.ok(JSON.stringify(stored).includes('Leave this draft'));
    if (process.argv.includes('--continuation')) {
      const fixtureControl = (operation, value) => page.evaluate(({ operation, value }) => fetch('/__send', {
        method: 'POST', body: JSON.stringify({ operation, value }) }).then((response) => response.json()), { operation, value });
      await fixtureControl('finish', 'session_four'); await fixtureControl('paginate');
      await page.getByRole('button', { name: 'Refresh lists', exact: true }).click();
      await page.getByLabel('Session pages', { exact: true }).getByRole('button', { name: 'Next page', exact: true }).click();
      await choose('four'); await mode('success'); await input().fill('New task after completion');
      await send().click(); await page.getByRole('textbox', { name: 'Follow-up message', exact: true }).waitFor();
      assert.equal(count(), 5);
      await choose('four');
      await page.getByRole('textbox', { name: 'Follow-up message', exact: true }).waitFor();
      await page.getByLabel('Session pages', { exact: true }).getByRole('button', { name: 'Back to first page', exact: true }).click();
      await page.getByLabel('Session pages', { exact: true }).getByRole('button', { name: 'Next page', exact: true }).click();
      await choose('three'); await choose('four');
      await page.getByRole('textbox', { name: 'Follow-up message', exact: true }).waitFor();
      assert.equal(count(), 5, 'Catalog navigation or reselect cannot replace the newly created current Run');
      await fixtureControl('finish', 'session_four'); await page.evaluate(() => window.generationSendFixture.control.refreshRun());
      await input().fill('Another task after completion');
      await page.waitForFunction(() => !document.querySelector('button.wb-send')?.disabled);
      assert.equal(count(), 5, 'Terminal observation must not automatically send another task');
      await page.screenshot({ path: path.join(output, 'single-send-terminal-next-task.png') });
    }
    await page.setViewportSize({ width: 390, height: 844 });
    await choose('three');
    await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
    await page.screenshot({ path: path.join(output, 'single-send-active-mobile.png') });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    assert.deepEqual(errors, []);
    assert.deepEqual(await page.evaluate(() => window.generationSendFixture.calls.filter((item) => ['prepare', 'confirm', 'credential', 'probe'].includes(item.operation))), []);
    console.log('Single Send browser passed: exact loops, automatic metadata registration, one send, unknown reload/resolve, draft preservation and late conversation response isolation; desktop/mobile screenshots.');
    }
  }
} catch (error) {
  console.error('Browser fixture errors:', errors, 'operations:', calls.map((item) => item.operation));
  if (page) { console.error(await page.locator('body').innerText()); await mkdir(output, { recursive: true });
    await page.screenshot({ path: path.join(output, 'single-send-failure.png') }); }
  throw error;
} finally {
  await browser?.close(); if (server) await new Promise((resolve) => server.httpServer.close(resolve));
  assert.ok(path.resolve(temporary).startsWith(path.resolve(tmpdir()) + path.sep));
  await rm(temporary, { recursive: true, force: true });
}
