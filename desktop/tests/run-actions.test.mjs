import assert from 'node:assert/strict';
import { test } from 'node:test';
import { RunActionsModel, runActionBlock } from '../src/renderer/features/workbench/runActionsModel.ts';
import { codec } from './human-interaction-fixtures.mjs';
import { runActionState as state } from './run-actions-fixtures.mjs';

const actions = { pause: 'pauseRun', continue: 'continueRun', cancel: 'cancelRun', retry: 'retryRun', recheck: 'recoverRun', guidance: 'submitGuidance' };
function setup() {
  const context = { calls: [], next: { outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' }, respond: null, keys: 0 };
  const bridge = Object.fromEntries(Object.values(actions).map((operation) => [operation, async (request) => {
    codec.validateRequest({ operation, id: request.runId, idempotencyKey: request.idempotencyKey, body: request.body });
    context.calls.push({ operation, request: structuredClone(request) });
    return context.respond ? context.respond(request) : context.next;
  }]));
  const model = new RunActionsModel(bridge, () => `command_${++context.keys}`);
  return { model, context };
}

for (const [action, operation] of Object.entries(actions)) {
  if (action === 'retry') continue;
  test(`${action} uses its frozen body and original Run without optimistic state changes`, async () => {
    const { model, context } = setup();
    const source = action === 'retry' ? state('failed') : action === 'recheck' ? state('recovery_required') : state('running', action === 'continue' ? 'paused' : 'active');
    const run = source.snapshot.run;
    if (action === 'guidance') model.editGuidance(run.id, '  Keep user changes.\n');
    const before = structuredClone(source);
    await model.submit(source, action, true);
    assert.equal(context.calls[0].operation, operation);
    assert.deepEqual(context.calls[0].request, { runId: run.id, idempotencyKey: 'command_1', body:
      ['pause', 'continue'].includes(action) ? { expected_pause_generation: run.pause_generation }
        : action === 'guidance' ? { kind: 'guidance', text: '  Keep user changes.\n' }
          : action === 'recheck' ? { action: 'recheck', expected_run_version: run.version } : { expected_run_version: run.version } });
    assert.deepEqual(source, before);
  });
}

test('stale or unavailable controls block new requests while cancellation retains its emergency path', async () => {
  const { model, context } = setup();
  const source = state();
  source.stale = true; source.connection = 'blocked'; source.error = 'STORAGE_UNAVAILABLE';
  for (const action of ['pause', 'continue', 'guidance', 'recheck', 'retry']) {
    assert.equal(runActionBlock(source, action, true), 'RUN_SNAPSHOT_STALE');
    await model.submit(source, action, true);
  }
  assert.equal(context.calls.length, 0);
  await model.submit(source, 'cancel', false);
  assert.equal(context.calls.length, 0);
  await model.submit(source, 'cancel', true);
  assert.deepEqual(context.calls.map((call) => call.operation), ['cancelRun']);
  const foreign = state(); foreign.selection.runId = 'run_foreign';
  assert.equal(runActionBlock(foreign, 'cancel', true), 'RUN_NOT_SELECTED');
  assert.equal(runActionBlock(state('succeeded'), 'retry', true), 'COMMAND_STATE_CHANGED');
  assert.equal(runActionBlock(state('cancelled'), 'guidance', true), 'COMMAND_STATE_CHANGED');
  assert.equal(runActionBlock(state('cancelling'), 'pause', true), 'COMMAND_STATE_CHANGED');
  assert.equal(runActionBlock(state('recovery_required', 'paused'), 'continue', true), 'COMMAND_STATE_CHANGED');
});

test('in-flight duplicate clicks coalesce without preventing an independent cancellation', async () => {
  const { model, context } = setup();
  const source = state();
  let finish;
  context.respond = () => new Promise((resolve) => { finish = resolve; });
  const pending = model.submit(source, 'pause', true);
  await model.submit(source, 'pause', true);
  assert.equal(context.calls.length, 1);
  context.respond = null;
  await model.submit(source, 'cancel', true);
  assert.equal(context.calls.length, 2);
  finish({ outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' });
  await pending;
});

test('unknown guidance keeps the immutable original request through edits, version changes and unavailable retries', async () => {
  const { model, context } = setup();
  const source = state(); const runId = source.selection.runId;
  model.editGuidance(runId, 'original');
  await model.submit(source, 'guidance', true);
  const original = structuredClone(context.calls[0]);
  assert.throws(() => { model.view(runId, 'guidance').attempt.request.body.text = 'replaced'; }, TypeError);
  model.editGuidance(runId, 'replacement');
  assert.equal(model.view(runId, 'guidance').draft, 'original');
  await model.submit(source, 'guidance', true);
  const foreign = structuredClone(source); foreign.selection.runId = 'different';
  await model.retryUnknown(foreign, 'guidance', true);
  await model.retryUnknown(source, 'guidance', false);
  assert.equal(context.calls.length, 1);
  source.snapshot.run.version += 10; source.stale = true; source.connection = 'blocked';
  context.next = { outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' };
  await model.retryUnknown(source, 'guidance', true);
  assert.equal(model.view(runId, 'guidance').result.outcome, 'unknown');
  assert.deepEqual(context.calls[1], original);
  assert.equal(context.keys, 1);
});

test('accepted commands wait for the receipt revision in a fresh snapshot before releasing their drafts', async () => {
  const { model, context } = setup();
  const source = state(); const run = source.snapshot.run;
  model.editGuidance(run.id, 'keep this until confirmed');
  context.next = { outcome: 'accepted', status: 202, receipt: { run: { ...run, version: run.version + 1, last_event_seq: run.last_event_seq + 2 } } };
  await model.submit(source, 'guidance', true);
  model.reconcile(source);
  assert.equal(model.view(run.id, 'guidance').draft, 'keep this until confirmed');
  await model.submit(source, 'guidance', true);
  assert.equal(context.calls.length, 1);
  run.version += 1; run.last_event_seq += 2; source.stale = true;
  model.reconcile(source);
  assert.equal(model.view(run.id, 'guidance').result.outcome, 'accepted');
  source.stale = false;
  model.reconcile(source);
  assert.equal(model.view(run.id, 'guidance').draft, '');
  assert.equal(model.view(run.id, 'guidance').result, undefined);
});

test('new Run retry requires generation confirmation and cannot allocate a key or call the bridge', async () => {
  const { model, context } = setup();
  const source = state('cancelled'); const before = structuredClone(source);
  context.next = { outcome: 'accepted', status: 201, receipt: { ...source.snapshot.run, id: 'run_retry', status: 'queued', retry_of_run_id: source.selection.runId } };
  await model.submit(source, 'retry', true);
  assert.equal(model.newRunId(source.selection.runId), null);
  assert.deepEqual(model.view(source.selection.runId, 'retry').result,
    { outcome: 'not_sent', code: 'GENERATION_CONFIRMATION_REQUIRED' });
  model.reconcile(source);
  await model.submit(source, 'retry', true);
  await model.retryUnknown(source, 'retry', true);
  assert.equal(context.calls.length, 0);
  assert.equal(context.keys, 0);
  assert.deepEqual(source, before);
});

test('guidance enforces Unicode and UTF-8 envelope bounds without truncating the retained draft', async () => {
  const { model, context } = setup();
  const source = state(); const runId = source.selection.runId;
  for (const [text, error] of [['  \n', 'GUIDANCE_EMPTY'], ['a'.repeat(16385), 'GUIDANCE_TOO_LARGE'],
    ['\u{1f600}'.repeat(16384), 'GUIDANCE_TOO_LARGE'], ['\u0000'.repeat(12000), 'GUIDANCE_TOO_LARGE']]) {
    model.editGuidance(runId, text);
    await model.submit(source, 'guidance', true);
    assert.equal(model.view(runId, 'guidance').error, error);
    assert.equal(model.view(runId, 'guidance').draft, text);
  }
  assert.equal(context.calls.length, 0);
  model.editGuidance(runId, 'a'.repeat(16384));
  await model.submit(source, 'guidance', true);
  assert.equal(context.calls.length, 1);
});

test('rejected guidance preserves its draft and an explicit new submission gets a new key', async () => {
  const { model, context } = setup();
  const source = state(); const runId = source.selection.runId;
  context.next = { outcome: 'rejected', code: 'INPUT_BACKLOG_FULL' };
  model.editGuidance(runId, 'first');
  await model.submit(source, 'guidance', true);
  model.editGuidance(runId, 'revised');
  await model.submit(source, 'guidance', true);
  assert.equal(context.calls[1].request.body.text, 'revised');
  assert.notEqual(context.calls[1].request.idempotencyKey, context.calls[0].request.idempotencyKey);
});

test('retention bounds never evict unknown work; transport exceptions remain fixed public failures', async () => {
  const { model, context } = setup();
  context.respond = async () => { throw new Error('Bearer private-token C:/private'); };
  for (let index = 0; index < 64; index += 1) {
    const source = state(); source.selection.runId = source.snapshot.run.id = `run_${index}`;
    await model.submit(source, 'pause', true);
  }
  const overflow = state(); overflow.selection.runId = overflow.snapshot.run.id = 'run_overflow';
  await model.submit(overflow, 'pause', true);
  assert.equal(model.view('run_overflow', 'pause').error, 'COMMAND_HISTORY_FULL');
  assert.deepEqual(model.view('run_0', 'pause').result, { outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' });
  assert.equal(context.calls.length, 64);
});
