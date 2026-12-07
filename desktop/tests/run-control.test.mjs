import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { RunControlBroker } from '../dist/electron/main/backend/controlBroker.js';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';
import { BackendHttpError, BackendTransportError } from '../dist/electron/main/backend/httpTransport.js';

const root = fileURLToPath(new URL('../../', import.meta.url));
const candidate = path.join(root, '.venv-contracts', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const { http } = JSON.parse(execFileSync(process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python'),
  [path.join(root, 'desktop/tests/backend-codec-reference.py'), '--fixtures'], {
    cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1' }, maxBuffer: 16 * 1024 * 1024,
  }));
const operations = ['pauseRun', 'continueRun', 'submitGuidance', 'answerQuestion', 'cancelRun', 'decideApproval', 'recoverRun'];
const clone = (value) => structuredClone(value);
const ready = { phase: 'ready', compatible: true, admission_open: true };
function fixture(operation) {
  const sample = http[operation];
  const snapshot = clone(http.getRun.response);
  const body = clone(sample.body);
  if ('expected_run_version' in body) snapshot.run.version = body.expected_run_version;
  if ('expected_pause_generation' in body) snapshot.run.pause_generation = body.expected_pause_generation;
  if (operation === 'answerQuestion') Object.assign(snapshot.question, {
    question_revision: body.question_revision, version: body.expected_question_version, status: 'pending', question_id: sample.id,
  });
  if (operation === 'decideApproval') {
    snapshot.approval = clone(sample.response.approval);
    Object.assign(snapshot.approval, { status: 'pending', version: body.expected_approval_version, approval_revision: body.approval_revision });
    snapshot.run.blocking_approval_id = sample.id;
  }
  return {
    selection: { runId: snapshot.run.id, sessionId: snapshot.run.session_id, workspaceId: snapshot.run.workspace_id },
    snapshot, connection: 'streaming', stale: false, error: null,
  };
}
function command(operation, changes = {}) {
  const sample = http[operation];
  return { runId: http.getRun.response.run.id, idempotencyKey: 'command_one', body: clone(sample.body),
    ...(['answerQuestion', 'decideApproval'].includes(operation) ? { targetId: sample.id } : {}), ...changes };
}
function setup(t, operation = 'pauseRun') {
  const context = { state: fixture(operation), calls: [], refreshes: 0, available: true,
    referenceVerified: false, recoveryAvailable: true, readiness: async () => ready,
    respond: async () => ({ status: http[operation].status, body: clone(http[operation].response) }) };
  const broker = new RunControlBroker({ request: async (request, options) => {
    context.calls.push({ request: clone(request), signal: options.signal });
    return context.respond(options.signal);
  } }, { state: () => context.state, available: () => context.available,
    recoveryAvailable: () => context.recoveryAvailable,
    readiness: (signal) => context.readiness(signal), refresh: () => { context.refreshes += 1; },
    referenceApprovalVerified: () => context.referenceVerified });
  t.after(() => broker.close());
  return { context, broker };
}
async function until(predicate) {
  const end = Date.now() + 1500;
  while (!predicate()) {
    assert.ok(Date.now() < end, 'condition timed out');
    await new Promise((resolve) => setTimeout(resolve, 1));
  }
}
function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

for (const operation of operations) {
  test(`${operation} refuses a replacement key while its original outcome is unknown`, async (t) => {
    const { context, broker } = setup(t, operation);
    context.referenceVerified = true;
    context.respond = async () => { throw new BackendTransportError('BACKEND_CONNECTION_FAILED'); };
    const original = command(operation);
    assert.equal((await broker.execute(operation, original)).outcome, 'unknown');
    const replacement = command(operation, { idempotencyKey: 'after_reload' });
    if (operation === 'submitGuidance') replacement.body.text = 'A different unsent draft';
    if (operation === 'decideApproval') replacement.body.decision = original.body.decision === 'approve' ? 'deny' : 'approve';
    const refusal = await broker.execute(operation, replacement);
    assert.equal(refusal.outcome, 'not_sent');
    assert.equal(refusal.code, 'COMMAND_OUTCOME_PENDING');
    assert.deepEqual(refusal.retained, { operation, request: original });
    assert.equal(context.calls.length, 1);
    assert.equal(Object.isFrozen(refusal.retained.request.body), true);
    assert.equal((await broker.execute(operation, refusal.retained.request)).outcome, 'unknown');
    assert.equal(context.calls.length, 2);
    assert.deepEqual(context.calls[0].request, context.calls[1].request);
  });
}

test('an in-flight original rejects a replacement key before another request starts', async (t) => {
  const { context, broker } = setup(t, 'submitGuidance');
  const pending = deferred();
  context.respond = async () => { await pending.promise; throw new BackendTransportError('BACKEND_CONNECTION_FAILED'); };
  const first = broker.execute('submitGuidance', command('submitGuidance'));
  await until(() => context.calls.length === 1);
  assert.equal((await broker.execute('submitGuidance', command('submitGuidance', { idempotencyKey: 'replacement' }))).code, 'COMMAND_IN_FLIGHT');
  assert.equal(context.calls.length, 1);
  pending.resolve();
  assert.equal((await first).outcome, 'unknown');
});

test('ordinary control authority cannot send recovery and the gate is checked again after readiness', async (t) => {
  const { context, broker } = setup(t, 'recoverRun');
  context.recoveryAvailable = false;
  assert.deepEqual(await broker.execute('recoverRun', command('recoverRun')), { outcome: 'not_sent', code: 'RECOVERY_UNAVAILABLE' });
  assert.equal(context.calls.length, 0);
  context.recoveryAvailable = true;
  context.readiness = async () => { context.recoveryAvailable = false; return ready; };
  assert.deepEqual(await broker.execute('recoverRun', command('recoverRun')), { outcome: 'not_sent', code: 'RECOVERY_UNAVAILABLE' });
  assert.equal(context.calls.length, 0);
});

test('temporary recovery capability loss cannot replace its original unknown key or body', async (t) => {
  const { context, broker } = setup(t, 'recoverRun');
  context.respond = async () => { throw new BackendTransportError('BACKEND_CONNECTION_FAILED'); };
  const original = command('recoverRun');
  assert.equal((await broker.execute('recoverRun', original)).outcome, 'unknown');
  context.recoveryAvailable = false;
  assert.equal((await broker.execute('recoverRun', original)).code, 'RECOVERY_UNAVAILABLE');
  context.recoveryAvailable = true;
  const replacement = await broker.execute('recoverRun', command('recoverRun', { idempotencyKey: 'new_recovery' }));
  assert.equal(replacement.code, 'COMMAND_OUTCOME_PENDING');
  assert.deepEqual(replacement.retained.request, original);
  assert.equal((await broker.execute('recoverRun', original)).outcome, 'unknown');
  assert.deepEqual(context.calls[0].request, context.calls[1].request);
});

test('pending guidance does not block cancellation or return another Runs original command', async (t) => {
  const { context, broker } = setup(t, 'submitGuidance');
  context.respond = async () => { throw new BackendTransportError('BACKEND_CONNECTION_FAILED'); };
  await broker.execute('submitGuidance', command('submitGuidance'));
  assert.equal((await broker.execute('cancelRun', command('cancelRun', { idempotencyKey: 'independent_cancel',
    body: { expected_run_version: context.state.snapshot.run.version } }))).outcome, 'unknown');
  context.state = fixture('submitGuidance');
  context.state.selection.runId = context.state.snapshot.run.id = 'another_run';
  assert.equal((await broker.execute('submitGuidance', command('submitGuidance', { runId: 'another_run', idempotencyKey: 'another_guidance' }))).outcome, 'unknown');
  assert.equal(context.calls.length, 3);
});

for (const operation of operations) {
  test(`${operation} consumes its frozen request and returns a bound receipt without rewriting lifecycle`, async (t) => {
    const { context, broker } = setup(t, operation);
    const before = clone(context.state);
    const result = await broker.execute(operation, command(operation));
    assert.equal(result.outcome, 'accepted');
    assert.deepEqual(context.calls[0].request, { operation, id: http[operation].id, idempotencyKey: 'command_one', body: http[operation].body });
    assert.deepEqual(context.state, before);
    assert.equal(context.refreshes, 1);
    assert.ok(Object.isFrozen(result.receipt));
  });
}

test('invalid operations, foreign targets and privilege fields never reach readiness or transport', async (t) => {
  const { context, broker } = setup(t);
  for (const [operation, input] of [['execute', command('pauseRun')], ['pauseRun', command('pauseRun', { token: 'secret' })],
    ['pauseRun', command('pauseRun', { runId: 'foreign' })], ['pauseRun', command('pauseRun', { targetId: 'other' })],
    ['pauseRun', command('pauseRun', { body: { expected_pause_generation: -1 } })]]) {
    assert.equal((await broker.execute(operation, input)).outcome, 'not_sent');
  }
  assert.equal(context.calls.length, 0);
});

test('retryRun requires new generation confirmation even with a valid current control binding', async (t) => {
  const { context, broker } = setup(t, 'retryRun');
  context.readiness = () => assert.fail('ordinary control readiness cannot authorize generation');
  for (const idempotencyKey of ['original_retry', 'original_retry', 'replacement_retry']) {
    assert.deepEqual(await broker.execute('retryRun', command('retryRun', { idempotencyKey })),
      { outcome: 'not_sent', code: 'GENERATION_CONFIRMATION_REQUIRED' });
  }
  assert.equal(context.calls.length, 0);
  assert.equal(context.refreshes, 0);
});

test('duplicate submissions share the in-flight request and committed receipt', async (t) => {
  const { context, broker } = setup(t);
  const pending = deferred();
  context.respond = () => pending.promise;
  const first = broker.execute('pauseRun', command('pauseRun'));
  const second = broker.execute('pauseRun', command('pauseRun'));
  await until(() => context.calls.length === 1);
  pending.resolve({ status: http.pauseRun.status, body: clone(http.pauseRun.response) });
  assert.deepEqual(await first, await second);
  context.state.stale = true;
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).outcome, 'accepted');
  assert.equal(context.calls.length, 1);
});

test('changed body under an existing key is rejected even when both requests are valid', async (t) => {
  const { context, broker } = setup(t, 'submitGuidance');
  await broker.execute('submitGuidance', command('submitGuidance'));
  assert.equal((await broker.execute('submitGuidance', command('submitGuidance', { body: { kind: 'guidance', text: 'changed' } }))).code,
    'IDEMPOTENCY_KEY_REUSED');
  assert.equal(context.calls.length, 1);
});

test('unknown acceptance retries only the exact original key/body despite newer versions', async (t) => {
  const { context, broker } = setup(t);
  context.respond = () => { throw new BackendTransportError('BACKEND_NETWORK_ERROR'); };
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).outcome, 'unknown');
  context.state.stale = true;
  context.state.snapshot.run.pause_generation += 1;
  context.respond = async () => ({ status: http.pauseRun.status, body: clone(http.pauseRun.response) });
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).outcome, 'accepted');
  assert.deepEqual(context.calls[0].request, context.calls[1].request);
  assert.equal(context.refreshes, 2);
});

test('a stale snapshot or changed version blocks new intent without silently substituting current versions', async (t) => {
  const { context, broker } = setup(t);
  context.state.stale = true;
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).code, 'RUN_SNAPSHOT_STALE');
  context.state.stale = false;
  context.state.snapshot.run.pause_generation += 1;
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).code, 'COMMAND_VERSION_CHANGED');
  assert.equal(context.calls.length, 0);
});

test('a local failure while retrying unknown acceptance does not erase the earlier uncertainty', async (t) => {
  const { context, broker } = setup(t);
  context.respond = () => { throw new BackendTransportError('BACKEND_NETWORK_ERROR'); };
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).outcome, 'unknown');
  context.readiness = async () => { throw new Error('readiness unavailable'); };
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).outcome, 'not_sent');
  context.readiness = async () => ready;
  context.respond = async () => ({ status: http.pauseRun.status, body: clone(http.pauseRun.response) });
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).outcome, 'accepted');
  assert.equal(context.calls.length, 2);
});

test('in-flight commands and unresolved command history have explicit capacity limits', async (t) => {
  const { context, broker } = setup(t);
  const pending = deferred();
  context.respond = async () => { await pending.promise; throw new BackendTransportError('BACKEND_NETWORK_ERROR'); };
  const attempts = ['pauseRun', 'continueRun', 'cancelRun', 'submitGuidance'].map((operation, index) => broker.execute(operation,
    command(operation, { idempotencyKey: `key_${index}`, body: ['pauseRun', 'continueRun'].includes(operation)
      ? { expected_pause_generation: context.state.snapshot.run.pause_generation }
      : operation === 'submitGuidance' ? http.submitGuidance.body : { expected_run_version: context.state.snapshot.run.version } })));
  await until(() => context.calls.length === 4);
  assert.equal((await broker.execute('recoverRun', command('recoverRun', { idempotencyKey: 'extra',
    body: { action: 'recheck', expected_run_version: context.state.snapshot.run.version } }))).code, 'COMMAND_BUSY');
  pending.resolve(ready);
  await Promise.all(attempts);
  for (let index = 4; index < 64; index += 1) {
    context.state = fixture('pauseRun');
    context.state.selection.runId = context.state.snapshot.run.id = `run_${index}`;
    assert.equal((await broker.execute('pauseRun', command('pauseRun', { runId: `run_${index}`, idempotencyKey: `key_${index}` }))).outcome, 'unknown');
  }
  context.state = fixture('pauseRun');
  context.state.selection.runId = context.state.snapshot.run.id = 'run_over_capacity';
  assert.equal((await broker.execute('pauseRun', command('pauseRun', { runId: 'run_over_capacity', idempotencyKey: 'over_capacity' }))).code, 'COMMAND_HISTORY_FULL');
  assert.equal(context.calls.length, 64);
});

test('selection/version changes while readiness is in flight prevent dispatch', async (t) => {
  const { context, broker } = setup(t);
  const pending = deferred();
  context.readiness = () => pending.promise;
  const attempt = broker.execute('pauseRun', command('pauseRun'));
  context.state = { ...fixture('pauseRun'), selection: context.state.selection };
  context.state.snapshot.run.pause_generation += 1;
  pending.resolve(ready);
  assert.equal((await attempt).code, 'COMMAND_VERSION_CHANGED');
  assert.equal(context.calls.length, 0);
});

test('an identical Run reopened under a new observer cannot receive an earlier pending intent', async (t) => {
  const { context, broker } = setup(t);
  const pending = deferred();
  context.readiness = () => pending.promise;
  const attempt = broker.execute('pauseRun', command('pauseRun'));
  context.state = fixture('pauseRun');
  pending.resolve(ready);
  assert.equal((await attempt).code, 'RUN_NOT_SELECTED');
  assert.equal(context.calls.length, 0);
});

test('current trusted capability is checked before readiness and again before dispatch', async (t) => {
  const { context, broker } = setup(t);
  context.available = false;
  context.readiness = () => assert.fail('unavailable connection cannot read readiness');
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).code, 'BACKEND_UNAVAILABLE');
  context.available = true;
  context.readiness = async () => { context.available = false; return ready; };
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).code, 'BACKEND_UNAVAILABLE');
  assert.equal(context.calls.length, 0);
  context.readiness = () => assert.fail('cancel bypasses readiness but not capability');
  assert.equal((await broker.execute('cancelRun', command('cancelRun'))).code, 'BACKEND_UNAVAILABLE');
  assert.equal(context.calls.length, 0);
});

test('capability withdrawal retains unknown identity and requires the same original request when restored', async (t) => {
  const { context, broker } = setup(t);
  context.respond = async () => { throw new BackendTransportError('BACKEND_CONNECTION_FAILED'); };
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).outcome, 'unknown');
  context.available = false;
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).code, 'BACKEND_UNAVAILABLE');
  context.available = true;
  assert.equal((await broker.execute('pauseRun', command('pauseRun', { body: { expected_pause_generation: 20 } }))).code, 'IDEMPOTENCY_KEY_REUSED');
  context.respond = async () => ({ status: http.pauseRun.status, body: clone(http.pauseRun.response) });
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).outcome, 'accepted');
  assert.deepEqual(context.calls[0].request, context.calls[1].request);
});

test('new intent cannot approve or answer a resource outside the selected snapshot', async (t) => {
  for (const operation of ['answerQuestion', 'decideApproval']) {
    const { context, broker } = setup(t, operation);
    assert.equal((await broker.execute(operation, command(operation, { targetId: 'foreign' }))).code, 'COMMAND_VERSION_CHANGED');
    assert.equal(context.calls.length, 0);
  }
});

test('incompatible control protocol never dispatches and does not consume a command key', async (t) => {
  const { context, broker } = setup(t);
  context.readiness = async () => ({ ...ready, compatible: false, phase: 'reconciling', admission_open: false });
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).code, 'PROTOCOL_INCOMPATIBLE');
  context.readiness = async () => ready;
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).outcome, 'accepted');
  assert.equal(context.calls.length, 1);
});

test('cancel reaches the known runtime even when readiness fails and the last snapshot is stale', async (t) => {
  const { context, broker } = setup(t, 'cancelRun');
  context.state.stale = true;
  context.readiness = async () => assert.fail('cancel must not wait for ordinary execution readiness');
  assert.equal((await broker.execute('cancelRun', command('cancelRun'))).outcome, 'accepted');
  assert.deepEqual(context.calls[0].request.body, http.cancelRun.body);
});

test('closed execution admission is not treated as the server control-command decision', async (t) => {
  const { context, broker } = setup(t);
  context.readiness = async () => ({ ...ready, admission_open: false, phase: 'reconciling' });
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).outcome, 'accepted');
  assert.equal(context.calls.length, 1);
});

test('server rejection exposes only a validated code; uncertain and malformed results remain unknown', async (t) => {
  const { context, broker } = setup(t);
  const body = { request_id: 'req', error: { code: 'UNAUTHENTICATED', message: 'private diagnostic', retryable: false, details: {} } };
  context.respond = () => { throw new BackendHttpError(401, body); };
  assert.deepEqual(await broker.execute('pauseRun', command('pauseRun')), { outcome: 'rejected', code: 'UNAUTHENTICATED' });
  context.respond = () => { throw new BackendHttpError(503, body); };
  assert.equal((await broker.execute('pauseRun', command('pauseRun', { idempotencyKey: 'two' }))).outcome, 'unknown');
  context.respond = async () => ({ status: 202, body: {} });
  assert.equal((await broker.execute('pauseRun', command('pauseRun', { idempotencyKey: 'two' }))).outcome, 'unknown');
});

test('foreign response Run is never accepted and mutable renderer input cannot retarget an in-flight request', async (t) => {
  const { context, broker } = setup(t);
  const pending = deferred();
  context.readiness = () => pending.promise;
  const input = command('pauseRun');
  const attempt = broker.execute('pauseRun', input);
  input.body.expected_pause_generation += 100;
  input.runId = 'foreign';
  context.respond = async () => {
    const body = clone(http.pauseRun.response);
    body.run.session_id = 'foreign';
    return { status: http.pauseRun.status, body };
  };
  pending.resolve(ready);
  assert.equal((await attempt).outcome, 'unknown');
  assert.equal(context.calls[0].request.body.expected_pause_generation, http.pauseRun.body.expected_pause_generation);
  assert.equal(context.calls[0].request.id, http.pauseRun.id);
});

for (const [operation, label, change] of [
  ['answerQuestion', 'question identity', (body) => { body.input.question_id = 'another_question'; body.run.blocking_question_id = 'another_question'; }],
  ['answerQuestion', 'question revision', (body) => { body.input.question_revision += 1; }],
  ['answerQuestion', 'answer disposition', (body) => { body.input.disposition = 'skipped'; delete body.input.values; }],
  ['answerQuestion', 'answer values', (body) => { body.input.values = { other_answer: 'different' }; }],
  ['decideApproval', 'approval identity', (body) => { body.approval.id = 'another_approval'; body.run.blocking_approval_id = 'another_approval'; }],
  ['decideApproval', 'approval revision', (body) => { body.approval.approval_revision += 1; }],
  ['decideApproval', 'approval decision', (body) => { body.approval.decision = 'deny'; body.approval.status = 'denied'; }],
]) {
  test(`same-Run ${label} mismatch preserves uncertainty and the original retry`, async (t) => {
    const { context, broker } = setup(t, operation);
    context.referenceVerified = true;
    const original = command(operation);
    const receipt = clone(http[operation].response);
    change(receipt);
    new FrozenV2BackendContractCodec().validateResponse(operation, http[operation].status, receipt);
    context.respond = async () => ({ status: http[operation].status, body: receipt });
    assert.deepEqual(await broker.execute(operation, original), { outcome: 'unknown', code: 'BACKEND_INVALID_RESPONSE' });
    const replacement = await broker.execute(operation, { ...original, idempotencyKey: 'replacement' });
    assert.equal(replacement.code, 'COMMAND_OUTCOME_PENDING');
    assert.deepEqual(replacement.retained.request, original);
    assert.equal(context.calls.length, 1);
    context.state.stale = true;
    context.respond = async () => ({ status: http[operation].status, body: clone(http[operation].response) });
    assert.equal((await broker.execute(operation, original)).outcome, 'accepted');
    assert.deepEqual(context.calls[0].request, context.calls[1].request);
  });
}

test('matching skip and submitted answer receipts accept original values independent of object key order', async (t) => {
  for (const disposition of ['skipped', 'submitted']) {
    const { context, broker } = setup(t, 'answerQuestion');
    const original = command('answerQuestion');
    original.body.disposition = disposition;
    const receipt = clone(http.answerQuestion.response);
    receipt.input.disposition = disposition;
    if (disposition === 'skipped') {
      delete original.body.values;
      delete receipt.input.values;
    } else {
      original.body.values = { ...original.body.values, confirmed: false, retries: 0, suites: ['Unit', 'Integration'] };
      receipt.input.values = Object.fromEntries(Object.entries(original.body.values).reverse());
    }
    context.respond = async () => ({ status: http.answerQuestion.status, body: receipt });
    assert.equal((await broker.execute('answerQuestion', original)).outcome, 'accepted');
    assert.deepEqual(context.calls[0].request.body, original.body);
  }
});

test('navigation aborts pending command transport and preserves uncertainty instead of cancelling the Run locally', async (t) => {
  const { context, broker } = setup(t);
  context.respond = (signal) => new Promise((_, reject) => signal.addEventListener('abort', () => reject(new BackendTransportError('BACKEND_CANCELLED')), { once: true }));
  const attempt = broker.execute('pauseRun', command('pauseRun'));
  await until(() => context.calls.length === 1);
  await broker.close();
  assert.equal((await attempt).outcome, 'unknown');
  assert.equal(context.state.snapshot.run.status, http.getRun.response.run.status);
  assert.equal((await broker.execute('pauseRun', command('pauseRun'))).code, 'BACKEND_UNAVAILABLE');
});

test('reference approvals require a main-owned verification fact at dispatch; denial remains available', async (t) => {
  const { context, broker } = setup(t, 'decideApproval');
  context.state.snapshot.approval.review.arguments_display = { mode: 'reference', content_ref: {
    artifact_id: 'projection', sha256: 'a'.repeat(64), size_bytes: 100, classification: 'redacted_projection',
  } };
  const input = command('decideApproval', { body: { ...http.decideApproval.body, decision: 'approve' } });
  assert.equal((await broker.execute('decideApproval', input)).code, 'APPROVAL_REVIEW_REQUIRED');
  assert.equal(context.calls.length, 0);
  context.referenceVerified = true;
  const pending = deferred();
  context.readiness = () => pending.promise;
  const attempt = broker.execute('decideApproval', input);
  context.referenceVerified = false;
  pending.resolve(ready);
  assert.equal((await attempt).code, 'APPROVAL_REVIEW_REQUIRED');
  context.readiness = async () => ready;
  context.respond = async () => {
    const body = clone(http.decideApproval.response);
    Object.assign(body.approval, { decision: 'deny', status: 'denied' });
    return { status: http.decideApproval.status, body };
  };
  assert.equal((await broker.execute('decideApproval', { ...input, body: { ...input.body, decision: 'deny' } })).outcome, 'accepted');
  assert.equal(context.calls.length, 1);
});

test('verified reference approval is sent once and unknown retry preserves the original request after proof invalidation', async (t) => {
  const { context, broker } = setup(t, 'decideApproval');
  context.state.snapshot.approval.review.arguments_display = { mode: 'reference', content_ref: {
    artifact_id: 'projection', sha256: 'a'.repeat(64), size_bytes: 100, classification: 'redacted_projection',
  } };
  context.referenceVerified = true;
  const input = command('decideApproval', { body: { ...http.decideApproval.body, decision: 'approve' } });
  context.respond = async () => { throw new BackendTransportError('BACKEND_NETWORK_ERROR'); };
  assert.equal((await broker.execute('decideApproval', input)).outcome, 'unknown');
  context.referenceVerified = false;
  context.state.stale = true;
  context.respond = async () => ({ status: http.decideApproval.status, body: clone(http.decideApproval.response) });
  assert.equal((await broker.execute('decideApproval', input)).outcome, 'accepted');
  assert.deepEqual(context.calls[0].request, context.calls[1].request);
});
