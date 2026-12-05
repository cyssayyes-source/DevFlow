import assert from 'node:assert/strict';
import { test } from 'node:test';
import { RunActionsModel } from '../src/renderer/features/workbench/runActionsModel.ts';
import { codec } from './human-interaction-fixtures.mjs';
import { recoveryState, laterRecoveryPage } from './run-recovery-fixtures.mjs';

function setup() {
  const state = recoveryState();
  const context = { calls: [], next: { outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' }, respond: null, keys: 0 };
  const model = new RunActionsModel({ recoverRun: async (request) => {
    codec.validateRequest({ operation: 'recoverRun', id: request.runId, idempotencyKey: request.idempotencyKey, body: request.body });
    context.calls.push(structuredClone(request));
    return context.respond ? context.respond(request) : context.next;
  } }, () => `recovery_${++context.keys}`);
  const runId = state.selection.runId;
  function draft(changes = {}) {
    model.selectRecoveryCall(state, 'call_unknown');
    model.editRecovery(runId, { judgment: 'unknown', evidenceRefs: ['evidence_original'], explanation: '  Keep unknown side effects.\n', ...changes });
  }
  return { model, state, context, runId, draft };
}

for (const judgment of ['not_started', 'completed', 'stopped', 'unknown']) {
  test(`${judgment} submits a user judgment without creating machine evidence or changing facts`, async () => {
    const { model, state, context, draft } = setup();
    draft({ judgment });
    const before = structuredClone(state);
    await model.submitRecovery(state, true);
    assert.deepEqual(context.calls, [{ runId: state.selection.runId, idempotencyKey: 'recovery_1', body: {
      action: 'resolve_call', expected_run_version: state.snapshot.run.version, call_id: 'call_unknown', judgment,
      evidence_refs: ['evidence_original'], explanation: '  Keep unknown side effects.\n' } }]);
    assert.deepEqual(state, before);
  });
}

test('finish_failed submits only a termination intent and retains the original Run status', async () => {
  const { model, state, context, runId, draft } = setup();
  draft({ action: 'finish_failed' });
  context.next = { outcome: 'accepted', status: 202, receipt: { ...state.snapshot.run,
    status: 'recovering', version: state.snapshot.run.version + 1, last_event_seq: state.snapshot.run.last_event_seq + 1 } };
  await model.submitRecovery(state, true);
  codec.validateResponse('recoverRun', context.next.status, context.next.receipt);
  assert.deepEqual(context.calls[0].body, { action: 'finish_failed', expected_run_version: state.snapshot.run.version,
    explanation: '  Keep unknown side effects.\n' });
  assert.equal(state.snapshot.run.status, 'recovery_required');
  assert.equal(model.view(runId, 'recheck').result.outcome, 'accepted');
});

test('recheck and adjudication share unknown key/body retention, including nested reference arrays', async () => {
  const { model, state, context, runId, draft } = setup();
  draft();
  await model.submitRecovery(state, true);
  const original = structuredClone(context.calls[0]);
  assert.throws(() => { model.view(runId, 'recheck').attempt.request.body.evidence_refs[0] = 'replacement'; }, TypeError);
  model.editRecovery(runId, { action: 'finish_failed', evidenceRefs: ['different'], explanation: 'replacement' });
  model.selectRecoveryCall(state, 'call_started');
  await model.submit(state, 'recheck', true);
  await model.submitRecovery(state, true);
  await model.retryUnknown(state, 'recheck', false);
  assert.equal(context.calls.length, 1);
  assert.equal(model.recoveryDraft(runId).action, 'resolve_call');
  assert.equal(model.recoveryDraft(runId).selected.call.call_id, 'call_unknown');
  state.snapshot.run.version += 5; state.stale = true;
  context.next = { outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' };
  await model.retryUnknown(state, 'recheck', true);
  assert.deepEqual(context.calls[1], original);
  assert.equal(model.view(runId, 'recheck').result.outcome, 'unknown');
  assert.equal(context.keys, 1);
});

test('an uncertain recheck blocks replacement with a different recovery intent', async () => {
  const { model, state, context, runId } = setup();
  await model.submit(state, 'recheck', true);
  model.editRecovery(runId, { action: 'finish_failed', explanation: 'changed' });
  await model.submitRecovery(state, true);
  assert.equal(model.recoveryDraft(runId).action, 'resolve_call');
  assert.equal(context.calls.length, 1);
  assert.equal(context.calls[0].body.action, 'recheck');
});

test('only started/unknown calls from the same snapshot or bound tools page may be selected', async () => {
  const { model, state, context, runId, draft } = setup();
  draft();
  const page = laterRecoveryPage(state);
  for (const change of [{ runId: 'foreign' }, { version: page.version + 1 }, { sequence: page.sequence + 1 }, { collection: 'messages' }]) {
    model.selectRecoveryCall(state, 'call_later_page', { ...page, ...change });
    assert.equal(model.recoveryDraft(runId).selected.call.call_id, 'call_unknown');
  }
  model.selectRecoveryCall(state, 'call_done');
  assert.equal(model.recoveryDraft(runId).selected, undefined);
  await model.submitRecovery(state, true);
  assert.equal(model.view(runId, 'recheck').error, 'RECOVERY_CALL_REQUIRED');
  model.selectRecoveryCall(state, 'call_later_page', page);
  await model.submitRecovery(state, true);
  assert.equal(context.calls[0].body.call_id, 'call_later_page');
});

test('a newer snapshot invalidates the selection but preserves the draft until explicit reselection', async () => {
  const { model, state, context, runId, draft } = setup();
  draft(); state.snapshot.run.version += 1; state.snapshot.run.last_event_seq += 1;
  await model.submitRecovery(state, true);
  assert.equal(model.view(runId, 'recheck').error, 'RECOVERY_CALL_CHANGED');
  assert.equal(context.calls.length, 0);
  assert.equal(model.recoveryDraft(runId).explanation, '  Keep unknown side effects.\n');
  model.selectRecoveryCall(state, 'call_unknown');
  await model.submitRecovery(state, true);
  assert.equal(context.calls[0].body.expected_run_version, state.snapshot.run.version);
});

test('required explanation, judgment and bounded unique IDs are validated without inventing evidence', async () => {
  const { model, state, context, runId, draft } = setup();
  for (const [patch, code] of [[{ explanation: ' \n' }, 'RECOVERY_EXPLANATION_REQUIRED'],
    [{ judgment: '' }, 'RECOVERY_JUDGMENT_REQUIRED'], [{ evidenceRefs: [] }, 'RECOVERY_EVIDENCE_INVALID'],
    [{ evidenceRefs: ['same', 'same'] }, 'RECOVERY_EVIDENCE_INVALID'], [{ evidenceRefs: ['../private'] }, 'RECOVERY_EVIDENCE_INVALID'],
    [{ evidenceRefs: ['http://foreign'] }, 'RECOVERY_EVIDENCE_INVALID'], [{ evidenceRefs: [''] }, 'RECOVERY_EVIDENCE_INVALID']]) {
    draft({ judgment: 'unknown', evidenceRefs: ['original'], explanation: 'original', ...patch });
    await model.submitRecovery(state, true);
    assert.equal(model.view(runId, 'recheck').error, code);
  }
  assert.equal(context.calls.length, 0);
});

test('Unicode and full JSON body limits reject oversized assessments without truncation', async () => {
  const { model, state, context, runId, draft } = setup();
  for (const explanation of ['a'.repeat(16385), '\u{1f600}'.repeat(16384), '\u0000'.repeat(12000)]) {
    draft({ explanation });
    await model.submitRecovery(state, true);
    assert.equal(model.view(runId, 'recheck').error, 'RECOVERY_TOO_LARGE');
    assert.equal(model.recoveryDraft(runId).explanation, explanation);
  }
  assert.equal(context.calls.length, 0);
  draft({ explanation: 'a'.repeat(16384), evidenceRefs: Array.from({ length: 32 }, (_, index) => `evidence_${index}`) });
  await model.submitRecovery(state, true);
  assert.equal(context.calls.length, 1);
});

test('stale/unavailable/non-recovery snapshots never send new adjudications', async () => {
  const { model, state, context, draft } = setup(); draft();
  await model.submitRecovery(state, false);
  state.stale = true; await model.submitRecovery(state, true);
  state.stale = false; state.snapshot.run.status = 'running'; await model.submitRecovery(state, true);
  assert.equal(context.calls.length, 0);
});

test('accepted adjudication waits for the complete fresh receipt revision before clearing its draft', async () => {
  const { model, state, context, runId, draft } = setup(); draft();
  const run = state.snapshot.run;
  context.next = { outcome: 'accepted', status: 202, receipt: { ...run, version: run.version + 1, last_event_seq: run.last_event_seq + 2 } };
  await model.submitRecovery(state, true);
  run.version += 1; run.last_event_seq += 1; model.reconcile(state);
  assert.equal(model.view(runId, 'recheck').result.outcome, 'accepted');
  run.last_event_seq += 1; state.stale = true; model.reconcile(state);
  assert.notEqual(model.recoveryDraft(runId).explanation, '');
  state.stale = false; model.reconcile(state);
  assert.equal(model.recoveryDraft(runId).explanation, '');
  assert.equal(model.view(runId, 'recheck').result, undefined);
});

test('in-flight recovery coalesces and rejected/exception outcomes preserve the draft', async () => {
  const { model, state, context, runId, draft } = setup(); draft();
  let finish;
  context.respond = () => new Promise((resolve) => { finish = resolve; });
  const pending = model.submitRecovery(state, true);
  await model.submitRecovery(state, true);
  await model.submit(state, 'recheck', true);
  assert.equal(context.calls.length, 1);
  finish({ outcome: 'rejected', code: 'RECOVERY_EVIDENCE_INVALID' }); await pending;
  model.editRecovery(runId, { explanation: 'revised' });
  context.respond = async () => { throw new Error('Bearer private-token C:/private'); };
  await model.submitRecovery(state, true);
  assert.equal(model.recoveryDraft(runId).explanation, 'revised');
  assert.equal(context.calls[1].idempotencyKey, 'recovery_2');
  assert.deepEqual(model.view(runId, 'recheck').result, { outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' });
});
