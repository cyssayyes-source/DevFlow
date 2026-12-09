import assert from 'node:assert/strict';
import { test } from 'node:test';
import Ajv from 'ajv';
import { HumanInteractionModel, answerFromDraft, interactionBlock } from '../src/renderer/features/workbench/humanInteractionModel.ts';
import { approvalState, codec, questionState, referenceApprovalState, validDraft } from './human-interaction-fixtures.mjs';

const question = (state) => ({ kind: 'question', value: state.snapshot.question });
const approval = (state) => ({ kind: 'approval', value: state.snapshot.approval });
function setup(state = questionState()) {
  const calls = [];
  let next = 0;
  const context = { respond: async () => ({ outcome: 'accepted', status: 202, receipt: {} }) };
  const bridge = Object.fromEntries(['answerQuestion', 'decideApproval'].map((operation) => [operation, async (request) => {
    codec.validateRequest({ operation, id: request.targetId, body: request.body, idempotencyKey: request.idempotencyKey });
    calls.push(structuredClone(request));
    return context.respond(request);
  }]));
  const model = new HumanInteractionModel(bridge, () => `intent_${++next}`);
  const target = state.snapshot.question ? question(state) : approval(state);
  if (target.kind === 'question') for (const [key, value] of Object.entries(validDraft)) model.edit(target, key, value);
  return { model, state, target, calls, context };
}

test('all bounded field types preserve explicit false, zero and fractional values; no defaults', () => {
  const state = questionState();
  const { body, errors } = answerFromDraft(state.snapshot.question, validDraft);
  assert.deepEqual(errors, []);
  assert.equal(body.values.confirmed, false);
  assert.equal(body.values.retries, 0);
  assert.equal(body.values.threshold, 87.5);
  assert.equal(Object.hasOwn(body.values, 'notes'), false);
  assert.equal(answerFromDraft(state.snapshot.question, {}).errors.length, 6);
});

test('CSP-safe field validation agrees with the authoritative question schema constraints', () => {
  const q = questionState().snapshot.question;
  const validate = new Ajv({ strict: false, allErrors: true }).compile(q.response_schema);
  const drafts = [validDraft, {}, { ...validDraft, notes: '' }, { ...validDraft, notes: 'x'.repeat(101) },
    { ...validDraft, summary: '' }, { ...validDraft, mode: 'other' }, { ...validDraft, suites: [] },
    { ...validDraft, suites: ['Unit', 'Unit'] }, { ...validDraft, suites: ['Unit', 'other'] },
    { ...validDraft, confirmed: 'false' }, { ...validDraft, retries: '1.5' },
    { ...validDraft, threshold: '-1' }, { ...validDraft, threshold: '100' },
    { ...validDraft, notes: '\u{1f642}'.repeat(100) }];
  for (const draft of drafts) {
    const result = answerFromDraft(q, draft);
    assert.equal(result.errors.length === 0, validate(result.body.values), JSON.stringify(draft));
  }
});

test('invalid enum, duplicate arrays, empty numeric input and unsafe numeric syntax never become answers', () => {
  const q = questionState().snapshot.question;
  for (const [key, value] of [['mode', 'invented'], ['suites', ['Unit', 'Unit']], ['suites', ['Unit', 'Integration', 'Smoke']],
    ['confirmed', 'false'], ['retries', ''], ['retries', '0x2'], ['retries', '1.5'], ['threshold', 'Infinity'], ['threshold', '101']]) {
    assert.ok(answerFromDraft(q, { ...validDraft, [key]: value }).errors.includes(key), `${key}: ${String(value)}`);
  }
  q.response_schema.properties.notes = { type: 'string', title: 'Note', maxLength: 1 };
  assert.deepEqual(answerFromDraft(q, { ...validDraft, notes: '\u{1F642}' }).errors, []);
});

test('UTF-8 answer limit includes command envelope and escaping', () => {
  const q = questionState().snapshot.question;
  q.response_schema.properties = Object.fromEntries(Array.from({ length: 16 }, (_, i) => [`field_${i}`, { type: 'string', title: 'Text', maxLength: 8192 }]));
  q.response_schema.required = [];
  const draft = Object.fromEntries(Object.keys(q.response_schema.properties).map((name) => [name, '\u4E2D'.repeat(8192)]));
  assert.ok(answerFromDraft(q, draft).errors.includes('$size'));
});

test('numeric answers reject underflow and rounding while retaining equivalent decimal spellings', () => {
  const q = questionState().snapshot.question;
  for (const [key, value] of [['threshold', '1e-400'], ['threshold', '0.100000000000000005'],
    ['threshold', '1.00000000000000001'], ['threshold', '1e400'], ['retries', '0.99999999999999999']]) {
    const result = answerFromDraft(q, { ...validDraft, [key]: value });
    assert.ok(result.errors.includes(key), `${key}: ${value}`);
    assert.equal(Object.hasOwn(result.body.values, key), false);
  }
  for (const [spelling, expected] of [['0.10', 0.1], ['1e-1', 0.1], [' 87.50 ', 87.5], ['0e-400', 0], ['1e-7', 1e-7]]) {
    const result = answerFromDraft(q, { ...validDraft, threshold: spelling });
    assert.deepEqual(result.errors, [], spelling);
    assert.equal(result.body.values.threshold, expected);
  }
  const integer = answerFromDraft(q, { ...validDraft, retries: '1.00e0' });
  assert.deepEqual(integer.errors, []);
  assert.equal(integer.body.values.retries, 1);
});

test('lossy numeric drafts never dispatch, remain editable and can be corrected before the first request', async () => {
  const { model, state, target, calls } = setup();
  model.edit(target, 'threshold', '1e-400');
  await model.submit(state, target, true, 'submit');
  assert.equal(calls.length, 0);
  assert.equal(model.view(target).draft.threshold, '1e-400');
  assert.deepEqual(model.view(target).errors, ['threshold']);
  assert.equal(model.view(target).attempt, undefined);
  model.edit(target, 'threshold', '0.10');
  await model.submit(state, target, true, 'submit');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.values.threshold, 0.1);
  assert.deepEqual(model.view(target).errors, []);
});

test('paused answer binds original question and does not continue or rewrite authoritative state', async () => {
  const { model, state, target, calls } = setup();
  const before = structuredClone(state);
  await model.submit(state, target, true, 'submit');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].targetId, target.value.question_id);
  assert.equal(calls[0].body.expected_question_version, target.value.version);
  assert.deepEqual(state, before);
  assert.deepEqual(model.view(target).draft, validDraft);
  await model.submit(state, target, true, 'submit');
  assert.equal(calls.length, 1);
});

test('unknown retry retains exact body and key across stale snapshots and cannot edit or send an alternate intent', async () => {
  const { model, state, target, calls, context } = setup();
  context.respond = async () => { throw new Error('transport lost'); };
  await model.submit(state, target, true, 'submit');
  model.edit(target, 'summary', 'replacement');
  await model.submit(state, target, true, 'skip');
  assert.equal(calls.length, 1);
  state.stale = true;
  context.respond = async () => ({ outcome: 'not_sent', code: 'BACKEND_NOT_READY' });
  await model.retry(state, target, true);
  assert.equal(model.view(target).result.outcome, 'unknown');
  context.respond = async () => ({ outcome: 'accepted', status: 202, receipt: {} });
  await model.retry(state, target, true);
  assert.deepEqual(calls[0], calls[1]);
  assert.deepEqual(calls[0], calls[2]);
  assert.equal(model.view(target).draft.summary, validDraft.summary);
});

test('new interaction revision does not retarget unknown request and keeps its original retry visible', async () => {
  const { model, state, target, calls, context } = setup();
  context.respond = async () => ({ outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' });
  await model.submit(state, target, true, 'submit');
  const newer = structuredClone(state);
  newer.snapshot.question.question_revision += 1;
  newer.snapshot.question.version += 1;
  assert.equal(model.uncertain(state.selection.runId).length, 1);
  assert.equal(interactionBlock(newer, target, true), 'INTERACTION_CHANGED');
  assert.deepEqual(model.view(question(newer)).draft, {});
  await model.retry(newer, target, true);
  assert.deepEqual(calls[0], calls[1]);
  newer.selection.runId = 'another';
  await model.retry(newer, target, true);
  assert.equal(calls.length, 2);
});

test('rejection preserves drafts; explicit resubmission gets a new key while not_sent can be corrected', async () => {
  const { model, state, target, calls, context } = setup();
  context.respond = async () => ({ outcome: 'rejected', code: 'QUESTION_VERSION_CONFLICT' });
  await model.submit(state, target, true, 'submit');
  model.edit(target, 'notes', 'retained');
  await model.submit(state, target, true, 'submit');
  assert.notEqual(calls[0].idempotencyKey, calls[1].idempotencyKey);
  assert.equal(model.view(target).draft.notes, 'retained');
});

test('skip is explicit and only exposed for allow_skip', async () => {
  const { model, state, target, calls } = setup();
  target.value.allow_skip = false;
  await model.submit(state, target, true, 'skip');
  assert.equal(calls.length, 0);
  target.value.allow_skip = true;
  await model.submit(state, target, true, 'skip');
  assert.equal(calls[0].body.disposition, 'skipped');
  assert.equal(Object.hasOwn(calls[0].body, 'values'), false);
});

test('recovering, stale, foreign, unavailable and obsolete targets never dispatch new answers', async () => {
  for (const mutate of [(state) => { state.stale = true; }, (state) => { state.snapshot.run.status = 'recovering'; },
    (state) => { state.selection.runId = 'another'; }, (state) => { state.connection = 'blocked'; },
    (state) => { state.snapshot.question.status = 'expired'; }]) {
    const { model, state, target, calls } = setup();
    mutate(state);
    await model.submit(state, target, true, 'submit');
    assert.equal(calls.length, 0);
    assert.deepEqual(model.view(target).draft, validDraft);
  }
  const { model, state, target, calls } = setup();
  await model.submit(state, target, false, 'submit');
  assert.equal(calls.length, 0);
});

test('approval binds Run, approval revision and version; reference arguments cannot be approved', async () => {
  const { model, state, target, calls } = setup(approvalState());
  await model.submit(state, target, true, 'approve');
  assert.equal(calls[0].body.expected_run_version, state.snapshot.run.version);
  assert.equal(calls[0].body.expected_approval_version, target.value.version);
  assert.equal(calls[0].body.approval_revision, target.value.approval_revision);
  const second = setup(referenceApprovalState());
  await second.model.submit(second.state, second.target, true, 'approve');
  assert.equal(second.calls.length, 0);
  await second.model.submit(second.state, second.target, true, 'deny');
  assert.equal(second.calls[0].body.decision, 'deny');
});

test('in-flight duplicate clicks coalesce and draft retention is bounded without evicting uncertain work', async () => {
  const { model, state, target, calls, context } = setup();
  let resolve;
  context.respond = () => new Promise((done) => { resolve = done; });
  const pending = model.submit(state, target, true, 'submit');
  await model.submit(state, target, true, 'submit');
  assert.equal(calls.length, 1);
  resolve({ outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' });
  await pending;
  for (let i = 0; i < 32; i++) {
    const next = structuredClone(target);
    next.value.question_revision += i + 1;
    model.edit(next, 'summary', 'draft');
    if (i === 31) assert.deepEqual(model.view(next).errors, ['$capacity']);
  }
  assert.equal(model.uncertain(state.selection.runId).length, 1);
});

test('reference approval renderer gate follows the exact displayed identity and is revoked on unmount', async () => {
  const { model, state, target, calls } = setup(referenceApprovalState());
  model.setApprovalVerified(target, true);
  const changed = structuredClone(target);
  changed.value.binding_hash = 'b'.repeat(64);
  await model.submit(state, changed, true, 'approve');
  assert.equal(calls.length, 0);
  model.setApprovalVerified(target, false);
  await model.submit(state, target, true, 'approve');
  assert.equal(calls.length, 0);
  model.setApprovalVerified(target, true);
  await model.submit(state, target, true, 'approve');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.decision, 'approve');
});

test('only accepted drafts are released after a fresh authoritative interaction change', async () => {
  const { model, state, target } = setup();
  await model.submit(state, target, true, 'submit');
  model.reconcile(state);
  assert.deepEqual(model.view(target).draft, validDraft);
  const next = structuredClone(state);
  next.snapshot.question.version += 1;
  next.snapshot.question.status = 'answered';
  next.stale = true;
  model.reconcile(next);
  assert.deepEqual(model.view(target).draft, validDraft);
  next.stale = false;
  model.reconcile(next);
  assert.deepEqual(model.view(target).draft, {});
  const unknown = setup();
  unknown.context.respond = async () => ({ outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' });
  await unknown.model.submit(unknown.state, unknown.target, true, 'submit');
  unknown.model.reconcile(next);
  assert.deepEqual(unknown.model.view(unknown.target).draft, validDraft);
});
