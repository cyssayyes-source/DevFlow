import assert from 'node:assert/strict';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { build, preview } from 'vite';
import { approvalState, codec, questionState, referenceApprovalState } from './human-interaction-fixtures.mjs';
import { runActionState } from './run-actions-fixtures.mjs';
import { RunControlBroker } from '../dist/electron/main/backend/controlBroker.js';
import { BackendTransportError } from '../dist/electron/main/backend/httpTransport.js';

const require = createRequire(import.meta.url);
const desktop = fileURLToPath(new URL('../', import.meta.url));
const output = path.resolve(desktop, '../output/playwright');
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-workbench-controls-'));
const states = { question: questionState(), active: runActionState(), approval: approvalState(),
  reference: referenceApprovalState(), recovery: runActionState('recovery_required', 'paused'), terminal: runActionState('failed') };
for (const [name, state] of Object.entries(states)) {
  const id = `run_${name}`, session = `session_${name}`;
  state.selection.runId = state.snapshot.run.id = id;
  state.selection.sessionId = state.snapshot.run.session_id = session;
  for (const message of state.snapshot.messages.items) { message.run_id = id; message.session_id = session; }
  for (const input of state.snapshot.inputs.items) input.run_id = id;
  if (state.snapshot.question) state.snapshot.question.run_id = id;
  if (state.snapshot.approval) state.snapshot.approval.run_id = id;
  codec.validateResponse('getRun', 200, state.snapshot);
}
states.recovery.snapshot.tools = [{ call_id: 'call_unverified', tool_name: 'process', tool_version: 2, status: 'unknown', context_revision: 0, based_input_seq: 0 }];
codec.validateResponse('getRun', 200, states.recovery.snapshot);
const workspace = { id: states.active.selection.workspaceId, name: 'Registered Project', canonical_root: 'C:\\projects\\registered', created_at: '2026-12-07T00:00:00Z' };
const sessions = Object.entries(states).map(([name, state]) => ({ id: state.selection.sessionId, workspace_id: workspace.id,
  title: `${name} task`, created_at: workspace.created_at, archived_at: null, current_run: state.snapshot.run }));
codec.validateResponse('listSessions', 200, { items: sessions, next_cursor: null });
const review = states.reference.snapshot.approval.review;
const display = { format: 'devflow.approval-display.v1', arguments_hash: review.arguments_hash,
  redaction_policy_version: review.redaction_policy_version, complete: true, containers: [{ path: '', type: 'object', size: 1 }],
  fields: [{ path: '/patch', value: { type: 'text', value: '<script>window.injected=true</script>' } }] };
let server, browser, page;
const errors = [];
const dispatched = [];
let selected = states.active;
let recoveryEnabled = false;
const broker = new RunControlBroker({ request: async (request) => {
  dispatched.push(structuredClone(request));
  throw new BackendTransportError('BACKEND_CONNECTION_FAILED');
} }, { state: () => selected, available: () => true, recoveryAvailable: () => recoveryEnabled,
  readiness: async () => ({ compatible: true }), refresh: () => {}, referenceApprovalVerified: () => true });
try {
  await build({ root: desktop, build: { outDir: temporary, emptyOutDir: false,
    rollupOptions: { input: path.join(desktop, 'tests/ui/workbench-controls.html') } } });
  server = await preview({ root: desktop, build: { outDir: temporary }, preview: { host: '127.0.0.1', port: 0 },
    plugins: [{ name: 'control-fixture', configurePreviewServer(instance) {
      instance.middlewares.use('/__command', async (request, response) => {
        try {
          const chunks = [];
          for await (const chunk of request) chunks.push(chunk);
          const command = JSON.parse(Buffer.concat(chunks).toString());
          selected = Object.values(states).find((state) => state.selection.runId === command.request.runId);
          response.setHeader('Content-Type', 'application/json');
          response.end(JSON.stringify(await broker.execute(command.operation, command.request)));
        } catch { response.statusCode = 500; response.end('{}'); }
      });
      instance.middlewares.use('/__controls', (_request, response) => {
        response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ states, workspace, sessions, display,
          controlsEnabled: process.argv.includes('--serve') }));
      });
    } }] });
  if (process.argv.includes('--serve')) {
    console.log(`Workbench fixture: http://127.0.0.1:${server.httpServer.address().port}/tests/ui/workbench-controls.html`);
    await new Promise((resolve) => { process.once('SIGINT', resolve); process.once('SIGTERM', resolve); });
  } else {
  const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
  browser = await chromium.launch({ channel: process.env.DEVFLOW_BROWSER_CHANNEL || 'msedge', headless: true });
  page = await browser.newPage({ viewport: { width: 1365, height: 1000 } });
  page.setDefaultTimeout(15_000);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/tests/ui/workbench-controls.html`);
  const select = async (name) => { await page.locator(`[data-session-id="session_${name}"]`).click();
    await page.waitForFunction((id) => document.querySelector('.run-facts-identity code')?.textContent === id, `run_${name}`); };
  const controls = page.getByRole('region', { name: 'Task actions', exact: true });
  await select('question');
  assert.equal(await page.getByRole('button', { name: 'Reasoning loop limit', exact: true }).count(), 0);
  assert.equal(await controls.count(), 0);
  assert.equal(await page.getByRole('button', { name: 'Submit answer', exact: true }).count(), 0);
  await page.evaluate(() => { window.workbenchControls.control.enabled = true; });
  const question = page.getByRole('region', { name: 'Answer question', exact: true });
  await question.waitFor();
  await mkdir(output, { recursive: true });
  const verifyInteractionDock = async () => {
    const layout = await page.evaluate(() => {
      const dock = document.querySelector('.wb-composer-interactions');
      const draft = document.querySelector('.wb-server-draft');
      const input = document.querySelector('#server-session-draft');
      return { dock: dock.getBoundingClientRect().toJSON(), draft: draft.getBoundingClientRect().toJSON(),
        input: input.getBoundingClientRect().toJSON(), height: innerHeight, width: innerWidth,
        documentWidth: document.documentElement.scrollWidth,
        oldPanel: document.querySelector('.wb-conversation-scroll .hitl-panel') !== null,
        scrollable: dock.scrollHeight > dock.clientHeight };
    });
    assert.equal(layout.oldPanel, false);
    assert.ok(layout.dock.height > 0 && layout.dock.bottom <= layout.draft.top);
    assert.ok(layout.input.top >= 0 && layout.input.bottom < layout.height);
    assert.ok(layout.documentWidth <= layout.width);
    assert.equal(layout.scrollable, true);
  };
  await verifyInteractionDock();
  await page.screenshot({ path: path.join(output, 'workbench-interaction-dock-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 375, height: 812 });
  await page.locator('.wb-mobile-sidebar-close').click();
  await verifyInteractionDock();
  await page.screenshot({ path: path.join(output, 'workbench-interaction-dock-mobile.png'), fullPage: true });
  await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
  await page.screenshot({ path: path.join(output, 'workbench-interaction-dock-dark-mobile.png'), fullPage: true });
  await page.setViewportSize({ width: 1280, height: 600 });
  await verifyInteractionDock();
  await page.setViewportSize({ width: 1365, height: 1000 });
  await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
  await page.getByRole('button', { name: 'Toggle sidebar', exact: true }).click();
  await question.getByRole('textbox', { name: 'Repair scope' }).fill('Keep user changes');
  await question.getByRole('radiogroup', { name: 'Validation mode' }).getByRole('radio', { name: 'Focused tests', exact: true }).check();
  await question.getByRole('checkbox', { name: 'Unit', exact: true }).check();
  await question.getByRole('radio', { name: 'No', exact: true }).check();
  await question.getByRole('textbox', { name: 'Retry limit' }).fill('0');
  await question.getByRole('textbox', { name: 'Coverage threshold' }).fill('87.5');
  await question.getByRole('button', { name: 'Submit answer', exact: true }).click();
  await question.getByText('Submission outcome is unknown. Draft retained', { exact: true }).waitFor();
  await select('active');
  assert.equal(await question.count(), 0);
  await select('question');
  assert.equal(await question.getByRole('textbox', { name: 'Repair scope' }).inputValue(), 'Keep user changes');
  await page.getByRole('button', { name: 'Local history', exact: true }).click();
  assert.equal(await controls.count(), 0);
  await page.getByRole('button', { name: 'Registered workspaces', exact: true }).click();
  await select('question');
  assert.equal(await question.getByRole('textbox', { name: 'Repair scope' }).isDisabled(), true);
  await question.getByRole('button', { name: 'Retry original request', exact: true }).click();
  let calls = await page.evaluate(() => window.workbenchControls.calls);
  assert.deepEqual(calls[0], calls[1]);
  assert.ok(calls.every((call) => call.operation === 'answerQuestion'));
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'workbench-controls-question-desktop.png'), fullPage: true });
  await select('active');
  const composer = page.locator('.wb-session-composer');
  const guidance = composer.getByRole('textbox', { name: 'Follow-up message', exact: true });
  await guidance.fill('Preserve original scope');
  await page.evaluate(() => { window.workbenchControls.control.delay = true; });
  await composer.getByRole('button', { name: 'Send follow-up', exact: true }).click();
  assert.equal(await guidance.isDisabled(), true);
  await select('approval');
  await page.evaluate(() => { window.workbenchControls.control.delay = false; window.workbenchControls.control.finish(); });
  await select('active');
  assert.equal(await guidance.inputValue(), 'Preserve original scope');
  assert.equal(await guidance.isDisabled(), true);
  await page.evaluate(() => { window.workbenchControls.failObservation(); window.workbenchControls.control.phase = 'reconciling'; });
  await controls.getByText('Connection is not synchronized. Showing last confirmed records', { exact: true }).waitFor();
  assert.equal(await controls.getByRole('button', { name: 'Pause', exact: true }).isDisabled(), true);
  assert.equal(await controls.getByRole('button', { name: 'Cancel task', exact: true }).isDisabled(), false);
  await page.waitForFunction(async () => (await window.devflowDesktop.getBackendStatus()).phase === 'reconciling');
  await controls.getByRole('button', { name: 'Cancel task', exact: true }).click();
  await controls.getByText('Operation outcome pending confirmation', { exact: true }).waitFor();
  await page.evaluate(() => { window.workbenchControls.control.phase = 'ready'; window.workbenchControls.control.enabled = false; });
  await controls.waitFor({ state: 'detached' });
  await page.evaluate(() => { window.workbenchControls.control.enabled = true; window.workbenchControls.publish('active'); });
  await controls.waitFor();
  assert.equal(await guidance.inputValue(), 'Preserve original scope');
  await composer.getByRole('button', { name: 'Retry original request', exact: true }).click();
  calls = await page.evaluate(() => window.workbenchControls.calls);
  const guidanceCalls = calls.filter((call) => call.operation === 'submitGuidance');
  assert.deepEqual(guidanceCalls[0], guidanceCalls[1]);
  await select('reference');
  const approval = page.getByRole('region', { name: 'Tool approval', exact: true });
  await approval.getByText('Complete arguments could not be verified. Approval is unavailable', { exact: true }).waitFor();
  await verifyInteractionDock();
  await page.locator('.wb-composer-interactions').evaluate((element) => { element.scrollTop = 0; });
  await page.screenshot({ path: path.join(output, 'workbench-interaction-approval-desktop.png'), fullPage: true });
  assert.equal(await approval.getByRole('button', { name: 'Approve this call', exact: true }).isDisabled(), true);
  assert.equal(await approval.getByRole('button', { name: 'Deny', exact: true }).isDisabled(), false);
  await page.evaluate(() => { window.workbenchControls.control.review = true; });
  await approval.getByRole('button', { name: 'Reload content', exact: true }).click();
  await approval.getByText('<script>window.injected=true</script>', { exact: true }).waitFor();
  await approval.getByRole('button', { name: 'Approve this call', exact: true }).click();
  assert.equal(await page.evaluate(() => window.injected), undefined);
  await select('recovery');
  const recovery = page.getByRole('region', { name: 'Recovery', exact: true });
  await recovery.getByRole('combobox', { name: 'Call to assess', exact: true }).selectOption('call_unverified');
  await recovery.getByRole('combobox', { name: 'User judgment', exact: true }).selectOption('unknown');
  await recovery.locator('.run-recovery-reference input').fill('manual_observation_fixture');
  await recovery.getByRole('textbox', { name: 'Assessment explanation', exact: true }).fill('Original process identity is unavailable');
  assert.equal(await controls.getByRole('button', { name: 'Recheck', exact: true }).isDisabled(), true);
  assert.equal(await recovery.getByRole('button', { name: 'Submit assessment', exact: true }).isDisabled(), true);
  assert.ok(dispatched.every((request) => request.operation !== 'recoverRun'));
  recoveryEnabled = true;
  await page.evaluate(() => { window.workbenchControls.control.recovery = true; });
  await page.waitForFunction(() => !document.querySelector('.run-recovery button[type="submit"]')?.disabled);
  await recovery.getByRole('button', { name: 'Submit assessment', exact: true }).click();
  await recovery.getByText('Submission outcome is unknown. Draft retained', { exact: true }).waitFor();
  recoveryEnabled = false;
  await page.evaluate(() => { window.workbenchControls.control.recovery = false; });
  await page.waitForFunction(() => document.querySelector('.run-recovery-result button')?.disabled === true);
  assert.equal(await controls.getByRole('button', { name: 'Retry original request', exact: true }).isDisabled(), true);
  assert.equal(await recovery.getByRole('textbox', { name: 'Assessment explanation', exact: true }).inputValue(), 'Original process identity is unavailable');
  assert.equal(dispatched.filter((request) => request.operation === 'recoverRun').length, 1);
  await page.screenshot({ path: path.join(output, 'workbench-controls-recovery-gated.png'), fullPage: true });
  await select('terminal');
  assert.equal(await page.getByRole('button', { name: 'Reasoning loop limit', exact: true }).count(), 1);
  assert.equal(await controls.getByRole('button', { name: 'Create retry task', exact: true }).count(), 0);
  assert.equal(await page.getByRole('button', { name: 'Send', exact: true }).isDisabled(), true);
  await select('active');
  await page.setViewportSize({ width: 375, height: 812 });
  assert.equal(await page.getByRole('button', { name: 'Reasoning loop limit', exact: true }).count(), 0);
  await page.locator('.wb-mobile-sidebar-close').click();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: path.join(output, 'workbench-controls-mobile.png'), fullPage: true });
  await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
  await page.screenshot({ path: path.join(output, 'workbench-controls-dark-mobile.png'), fullPage: true });
  calls = await page.evaluate(() => window.workbenchControls.calls);
  for (const { operation, request } of calls) codec.validateRequest({ operation, id: request.targetId ?? request.runId,
    idempotencyKey: request.idempotencyKey, body: request.body });
  assert.ok(calls.some((call) => call.operation === 'recoverRun'));
  assert.ok(calls.every((call) => !['createRun', 'retryRun', 'continueRun'].includes(call.operation)));
  const originalGuidance = dispatched.find((request) => request.operation === 'submitGuidance');
  const beforeReload = dispatched.length;
  await page.setViewportSize({ width: 1365, height: 1000 });
  await page.reload();
  await select('active');
  await page.evaluate(() => { window.workbenchControls.control.enabled = true; });
  await controls.waitFor();
  await guidance.fill('New draft after reload');
  await composer.getByRole('button', { name: 'Send follow-up', exact: true }).click();
  const retained = composer.getByRole('complementary', { name: 'Original request pending confirmation', exact: true });
  await retained.waitFor();
  assert.equal(dispatched.length, beforeReload);
  assert.equal(await guidance.inputValue(), 'New draft after reload');
  assert.ok((await retained.textContent()).includes(originalGuidance.body.text));
  assert.ok((await retained.textContent()).includes(originalGuidance.idempotencyKey));
  await composer.getByRole('button', { name: 'Retry original request', exact: true }).click();
  await composer.getByText('Submission outcome is unknown. Draft retained', { exact: true }).waitFor();
  assert.equal(dispatched.length, beforeReload + 1);
  assert.deepEqual(dispatched.at(-1), originalGuidance);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.locator('.wb-mobile-sidebar-close').click();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: path.join(output, 'workbench-controls-reloaded-mobile.png'), fullPage: true });
  assert.deepEqual(errors, []);
  console.log('Workbench controls passed: capability gate, control composition, retained original requests across sessions/local history and actual page reload, unchanged replacement draft, no automatic redispatch, stale emergency cancellation, revocation and desktop/narrow/dark.');
  }
} catch (error) {
  await mkdir(output, { recursive: true });
  await page?.screenshot({ path: path.join(output, 'workbench-controls-failure.png') }).catch(() => undefined);
  throw error;
} finally {
  await browser?.close();
  await broker.close();
  if (server) await new Promise((resolve) => server.httpServer.close(resolve));
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  assert.ok(path.basename(temporary).startsWith('devflow-workbench-controls-'));
  await rm(temporary, { recursive: true, force: true });
}
