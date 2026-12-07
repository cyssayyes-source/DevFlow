import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { RunControlIpc } from '../dist/electron/main/backend/controlIpc.js';
import { BackendTransportError } from '../dist/electron/main/backend/httpTransport.js';
import { RunActionsModel } from '../src/renderer/features/workbench/runActionsModel.ts';
import { HumanInteractionModel } from '../src/renderer/features/workbench/humanInteractionModel.ts';
import { questionState, validDraft } from './human-interaction-fixtures.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const candidate = path.join(root, '.venv-contracts', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const { http } = JSON.parse(execFileSync(process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python'),
  [path.join(root, 'desktop/tests/backend-codec-reference.py'), '--fixtures'], {
    cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1' }, maxBuffer: 16 * 1024 * 1024,
  }));
const channels = { 'backend:pause-run': 'pauseRun', 'backend:continue-run': 'continueRun', 'backend:submit-guidance': 'submitGuidance',
  'backend:answer-question': 'answerQuestion', 'backend:cancel-run': 'cancelRun', 'backend:decide-approval': 'decideApproval',
  'backend:recover-run': 'recoverRun', 'backend:retry-run': 'retryRun' };
const clone = (value) => structuredClone(value);
function command(operation, changes = {}) {
  const sample = http[operation];
  return { runId: http.getRun.response.run.id, idempotencyKey: 'command_one', body: clone(sample.body),
    ...(['answerQuestion', 'decideApproval'].includes(operation) ? { targetId: sample.id } : {}), ...changes };
}
function setup(t, operation = 'pauseRun', { bind = true } = {}) {
  const handlers = new Map();
  const selected = {};
  const snapshot = clone(http.getRun.response);
  const body = http[operation].body;
  if ('expected_run_version' in body) snapshot.run.version = body.expected_run_version;
  if ('expected_pause_generation' in body) snapshot.run.pause_generation = body.expected_pause_generation;
  if (operation === 'answerQuestion') Object.assign(snapshot.question, { question_id: http[operation].id, status: 'pending',
    question_revision: body.question_revision, version: body.expected_question_version });
  if (operation === 'decideApproval') {
    snapshot.approval = { ...clone(http[operation].response.approval), status: 'pending',
      approval_revision: body.approval_revision, version: body.expected_approval_version };
    snapshot.run.blocking_approval_id = http[operation].id;
  }
  const context = {
    selected, handlers, calls: [], refreshes: 0, available: true, recoveryAvailable: true,
    state: { selection: { runId: snapshot.run.id, sessionId: snapshot.run.session_id, workspaceId: snapshot.run.workspace_id },
      snapshot, connection: 'streaming', stale: false, error: null },
    readiness: async () => ({ compatible: true, admission_open: true, phase: 'ready' }),
    respond: async () => ({ status: http[operation].status, body: clone(http[operation].response) }),
  };
  const owner = new RunControlIpc({ handle: (channel, listener) => handlers.set(channel, listener), removeHandler: (channel) => handlers.delete(channel) },
    (event) => event === context.selected);
  const transport = { request: (request, options) => {
    context.calls.push({ request: clone(request), signal: options.signal });
    return context.respond(options.signal);
  } };
  const source = { state: () => context.state, available: () => context.available,
    recoveryAvailable: () => context.recoveryAvailable,
    readiness: (signal) => context.readiness(signal), refresh: () => { context.refreshes += 1; } };
  if (bind) owner.bind(transport, source);
  t.after(() => owner.close());
  return { owner, context, transport, source, invoke: (channel, ...args) => handlers.get(channel)(context.selected, ...args) };
}
async function until(predicate) {
  const deadline = Date.now() + 1500;
  while (!predicate()) {
    assert.ok(Date.now() < deadline, 'condition timed out');
    await new Promise((resolve) => setTimeout(resolve, 1));
  }
}

test('only eight fixed command channels are registered; unbound and foreign calls fail before dispatch', async (t) => {
  const { context, invoke } = setup(t, 'pauseRun', { bind: false });
  assert.deepEqual([...context.handlers.keys()], Object.keys(channels));
  for (const [channel, operation] of Object.entries(channels)) {
    assert.deepEqual(await invoke(channel, command(operation)), { outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' });
    assert.deepEqual(await context.handlers.get(channel)({}, command(operation)), { outcome: 'not_sent', code: 'INVALID_COMMAND' });
    assert.deepEqual(await invoke(channel, command(operation), {}), { outcome: 'not_sent', code: 'INVALID_COMMAND' });
    assert.deepEqual(await invoke(channel), { outcome: 'not_sent', code: 'INVALID_COMMAND' });
  }
  assert.equal(context.calls.length, 0);
});

for (const [channel, operation] of Object.entries(channels)) {
  if (operation === 'retryRun') continue;
  test(`${channel} invokes only ${operation} using the shared selected snapshot`, async (t) => {
    const { context, invoke } = setup(t, operation);
    assert.equal((await invoke(channel, command(operation))).outcome, 'accepted');
    assert.deepEqual(context.calls[0].request, { operation, id: http[operation].id, idempotencyKey: 'command_one', body: http[operation].body });
    assert.equal(context.refreshes, 1);
    assert.equal((await invoke(channel, command(operation, { idempotencyKey: 'foreign', url: 'https://foreign' }))).code, 'INVALID_COMMAND');
    assert.equal(context.calls.length, 1);
  });
}

test('the retry IPC channel cannot turn ordinary control binding into new generation authority', async (t) => {
  const { context, invoke } = setup(t, 'retryRun');
  assert.deepEqual(await invoke('backend:retry-run', command('retryRun')),
    { outcome: 'not_sent', code: 'GENERATION_CONFIRMATION_REQUIRED' });
  assert.equal(context.calls.length, 0);
});

test('recover IPC requires the main capability check even when ordinary controls are bound', async (t) => {
  const { context, invoke } = setup(t, 'recoverRun');
  context.recoveryAvailable = false;
  assert.deepEqual(await invoke('backend:recover-run', command('recoverRun')),
    { outcome: 'not_sent', code: 'RECOVERY_UNAVAILABLE' });
  assert.equal(context.calls.length, 0);
  assert.equal((await invoke('backend:recover-run', { ...command('recoverRun'), recoveryAvailable: true })).code, 'INVALID_COMMAND');
});

test('navigation aborts HTTP without cancelling the Run or losing unknown key/body history', async (t) => {
  const { owner, context, invoke } = setup(t);
  context.respond = (signal) => new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(new BackendTransportError('BACKEND_CANCELLED')), { once: true }));
  const first = invoke('backend:pause-run', command('pauseRun'));
  await until(() => context.calls.length === 1);
  owner.resetRenderer();
  assert.equal((await first).outcome, 'unknown');
  assert.equal(context.calls[0].signal.aborted, true);
  context.state.snapshot.run.pause_generation += 1;
  const changed = command('pauseRun', { body: { expected_pause_generation: context.state.snapshot.run.pause_generation } });
  assert.equal((await invoke('backend:pause-run', changed)).code, 'IDEMPOTENCY_KEY_REUSED');
  context.respond = async () => ({ status: http.pauseRun.status, body: clone(http.pauseRun.response) });
  assert.equal((await invoke('backend:pause-run', command('pauseRun'))).outcome, 'accepted');
  assert.deepEqual(context.calls[1].request, context.calls[0].request);
  assert.equal(context.calls[1].signal.aborted, false);
  assert.equal((await invoke('backend:pause-run', command('pauseRun'))).outcome, 'accepted');
  assert.equal(context.calls.length, 2);
  assert.ok(context.calls.every(({ request }) => request.operation === 'pauseRun'));
});

test('renderer reset restores unknown guidance without sending the replacement draft', async (t) => {
  const { owner, context, invoke } = setup(t, 'submitGuidance');
  const bridge = { submitGuidance: (input) => invoke('backend:submit-guidance', input) };
  context.respond = async () => { throw new BackendTransportError('BACKEND_CONNECTION_FAILED'); };
  const first = new RunActionsModel(bridge, () => 'before_reload');
  const runId = context.state.selection.runId;
  first.editGuidance(runId, 'Original instruction');
  await first.submit(context.state, 'guidance', true);
  assert.equal(context.calls.length, 1);
  owner.resetRenderer();
  context.state = { ...context.state, selection: { ...context.state.selection } };
  const replacement = new RunActionsModel(bridge, () => 'after_reload');
  replacement.editGuidance(runId, 'Different unsent draft');
  await replacement.submit(context.state, 'guidance', true);
  const retained = replacement.view(runId, 'guidance');
  assert.equal(retained.result.outcome, 'unknown');
  assert.equal(retained.restored, true);
  assert.equal(retained.draft, 'Different unsent draft');
  assert.equal(retained.attempt.request.idempotencyKey, 'before_reload');
  assert.equal(retained.attempt.request.body.text, 'Original instruction');
  assert.equal(context.calls.length, 1);
  context.respond = async () => ({ status: http.submitGuidance.status, body: clone(http.submitGuidance.response) });
  await replacement.retryUnknown(context.state, 'guidance', true);
  assert.equal(context.calls.length, 2);
  assert.deepEqual(context.calls[1].request, context.calls[0].request);
  assert.equal(replacement.view(runId, 'guidance').result.outcome, 'accepted');
  const receipt = http.submitGuidance.response.run ?? http.submitGuidance.response;
  Object.assign(context.state.snapshot.run, { version: receipt.version, last_event_seq: receipt.last_event_seq });
  replacement.reconcile(context.state);
  assert.equal(replacement.view(runId, 'guidance').draft, 'Different unsent draft');
  assert.equal(replacement.view(runId, 'guidance').attempt, undefined);
  assert.equal(context.calls.length, 2);
  context.respond = async () => { throw new BackendTransportError('BACKEND_CONNECTION_FAILED'); };
  await replacement.submit(context.state, 'guidance', true);
  assert.equal(context.calls.length, 3);
  assert.equal(context.calls[2].request.idempotencyKey, 'after_reload');
  assert.equal(context.calls[2].request.body.text, 'Different unsent draft');
  assert.equal(replacement.view(runId, 'guidance').restored, false);
});

test('renderer reset restores the original approval decision and cannot send an opposite replacement', async (t) => {
  const { owner, context, invoke } = setup(t, 'decideApproval');
  Object.assign(context.state.snapshot.run, { status: 'waiting_approval', blocking_question_id: null });
  const target = { kind: 'approval', value: context.state.snapshot.approval };
  const bridge = { decideApproval: (input) => invoke('backend:decide-approval', input) };
  context.respond = async () => { throw new BackendTransportError('BACKEND_CONNECTION_FAILED'); };
  const first = new HumanInteractionModel(bridge, () => 'decision_before_reload');
  await first.submit(context.state, target, true, 'deny');
  assert.equal(context.calls.length, 1);
  owner.resetRenderer();
  const replacement = new HumanInteractionModel(bridge, () => 'decision_after_reload');
  replacement.setApprovalVerified(target, true);
  await replacement.submit(context.state, target, true, 'approve');
  const retained = replacement.view(target);
  assert.equal(retained.result.outcome, 'unknown');
  assert.equal(retained.restored, true);
  assert.equal(retained.attempt.request.body.decision, 'deny');
  assert.equal(retained.attempt.request.idempotencyKey, 'decision_before_reload');
  assert.equal(context.calls.length, 1);
  await replacement.retry(context.state, target, true);
  assert.equal(context.calls.length, 2);
  assert.deepEqual(context.calls[1].request, context.calls[0].request);
});

test('renderer reset retains original numeric and boolean answers while keeping the new draft unsent', async (t) => {
  const { owner, context, invoke } = setup(t, 'answerQuestion');
  context.state = questionState();
  const target = { kind: 'question', value: context.state.snapshot.question };
  const bridge = { answerQuestion: (input) => invoke('backend:answer-question', input) };
  context.respond = async () => { throw new BackendTransportError('BACKEND_CONNECTION_FAILED'); };
  const first = new HumanInteractionModel(bridge, () => 'answer_before_reload');
  for (const [name, value] of Object.entries(validDraft)) first.edit(target, name, value);
  await first.submit(context.state, target, true, 'submit');
  owner.resetRenderer();
  const replacement = new HumanInteractionModel(bridge, () => 'answer_after_reload');
  for (const [name, value] of Object.entries({ ...validDraft, summary: 'Different answer draft', confirmed: true })) replacement.edit(target, name, value);
  await replacement.submit(context.state, target, true, 'submit');
  assert.equal(context.calls.length, 1);
  const retained = replacement.view(target);
  assert.equal(retained.restored, true);
  assert.equal(retained.draft.summary, 'Different answer draft');
  assert.equal(retained.attempt.request.body.values.confirmed, false);
  assert.equal(retained.attempt.request.body.values.retries, 0);
  assert.equal(retained.attempt.request.body.values.threshold, 87.5);
  context.respond = async () => {
    const body = clone(http.answerQuestion.response);
    Object.assign(body.input, { question_id: target.value.question_id, question_revision: target.value.question_revision,
      disposition: 'submitted', values: clone(retained.attempt.request.body.values) });
    return { status: http.answerQuestion.status, body };
  };
  await replacement.retry(context.state, target, true);
  assert.equal(context.calls.length, 2);
  assert.deepEqual(context.calls[1].request, context.calls[0].request);
  assert.equal(replacement.view(target).result.outcome, 'accepted');
});

test('a readiness implementation that ignores cancellation cannot dispatch after renderer replacement', async (t) => {
  const { owner, context, invoke } = setup(t);
  let complete;
  context.readiness = () => new Promise((resolve) => { complete = resolve; });
  const first = invoke('backend:pause-run', command('pauseRun'));
  await until(() => complete);
  owner.resetRenderer();
  complete({ compatible: true, admission_open: true, phase: 'ready' });
  assert.equal((await first).outcome, 'not_sent');
  assert.equal(context.calls.length, 0);
  context.readiness = async () => ({ compatible: true, admission_open: true, phase: 'ready' });
  assert.equal((await invoke('backend:pause-run', command('pauseRun'))).outcome, 'accepted');
});

test('even a navigation microtask after readiness validation prevents transport dispatch', async (t) => {
  const { owner, context, invoke } = setup(t);
  context.readiness = async () => {
    queueMicrotask(() => queueMicrotask(() => owner.resetRenderer()));
    return { compatible: true, admission_open: true, phase: 'ready' };
  };
  const result = await invoke('backend:pause-run', command('pauseRun'));
  assert.notEqual(result.outcome, 'accepted');
  assert.equal(context.calls.length, 0);
});

test('cancel still reaches runtime when stale and readiness is unavailable', async (t) => {
  const { context, invoke } = setup(t, 'cancelRun');
  context.state.stale = true;
  context.readiness = () => assert.fail('cancel must bypass readiness');
  assert.equal((await invoke('backend:cancel-run', command('cancelRun'))).outcome, 'accepted');
});

test('bound IPC cannot bypass withdrawn trusted backend availability', async (t) => {
  const { context, invoke } = setup(t, 'cancelRun');
  context.available = false;
  assert.deepEqual(await invoke('backend:cancel-run', command('cancelRun')), { outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' });
  assert.equal(context.calls.length, 0);
  context.available = true;
  assert.equal((await invoke('backend:cancel-run', command('cancelRun'))).outcome, 'accepted');
});

test('the bridge bounds pending duplicate IPC and refuses rebinding or dispatch after close', async (t) => {
  const { owner, context, transport, source, invoke } = setup(t);
  let complete;
  context.respond = () => new Promise((resolve) => { complete = resolve; });
  const pending = Array.from({ length: 16 }, () => invoke('backend:pause-run', command('pauseRun')));
  await until(() => complete);
  assert.equal((await invoke('backend:pause-run', command('pauseRun'))).code, 'COMMAND_BUSY');
  assert.equal(context.calls.length, 1);
  assert.throws(() => owner.bind(transport, source), /CONTROL_BINDING_EXISTS/);
  complete({ status: http.pauseRun.status, body: clone(http.pauseRun.response) });
  assert.ok((await Promise.all(pending)).every((result) => result.outcome === 'accepted'));
  const handler = context.handlers.get('backend:pause-run');
  await owner.close();
  assert.equal(context.handlers.size, 0);
  assert.equal((await handler(context.selected, command('pauseRun'))).code, 'BACKEND_UNAVAILABLE');
  assert.throws(() => owner.bind(transport, source), /CONTROL_BINDING_EXISTS/);
});

test('late receipts are withheld from a sender that no longer owns the main frame', async (t) => {
  const { context, invoke } = setup(t);
  let complete;
  context.respond = () => new Promise((resolve) => { complete = resolve; });
  const result = invoke('backend:pause-run', command('pauseRun'));
  await until(() => complete);
  context.selected = {};
  complete({ status: http.pauseRun.status, body: clone(http.pauseRun.response) });
  assert.deepEqual(await result, { outcome: 'unknown', code: 'COMMAND_DELIVERY_INTERRUPTED' });
  const replacement = await invoke('backend:pause-run', command('pauseRun', { idempotencyKey: 'after_lost_receipt' }));
  assert.equal(replacement.code, 'COMMAND_OUTCOME_PENDING');
  assert.deepEqual(replacement.retained.request, command('pauseRun'));
  assert.equal(context.calls.length, 1);
  assert.equal((await invoke('backend:pause-run', command('pauseRun'))).outcome, 'accepted');
  assert.equal(context.calls.length, 1);
});

test('retained command contents are withheld when renderer ownership changes before delivery', async (t) => {
  const { owner, context, invoke } = setup(t, 'submitGuidance');
  context.respond = async () => { throw new BackendTransportError('BACKEND_CONNECTION_FAILED'); };
  await invoke('backend:submit-guidance', command('submitGuidance'));
  const result = invoke('backend:submit-guidance', command('submitGuidance', { idempotencyKey: 'replacement' }));
  owner.resetRenderer();
  assert.deepEqual(await result, { outcome: 'unknown', code: 'COMMAND_DELIVERY_INTERRUPTED' });
  assert.equal(context.calls.length, 1);
});
