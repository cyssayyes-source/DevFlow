import assert from 'node:assert/strict';
import test from 'node:test';
import { GenerationHistoryModel } from '../src/renderer/features/workbench/generationHistoryModel.ts';
import { run, status } from './generation-fixtures.mjs';

const view = (suffix = 'one') => ({ handle: `handle_${suffix}`, requestId: `request_${suffix}`, workspaceId: 'workspace_one',
  sessionId: 'session_one', outcome: 'unknown', status: { ...status(), intent: { ...status().intent, intent_id: `intent_${suffix}` } } });
const history = (attempts) => ({ ok: true, value: { profiles: [], mutations: [], attempts } });
const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };
const created = (entry) => ({ ...entry, outcome: 'observed', status: { ...entry.status, run: run(), state: 'consumed',
  authorization: 'active', confirmable: false, credential_state: 'installed', confirmation_id: 'confirmation_one',
  worker_state: 'finished', execution: 'started', observation_id: 2 } });

test('history loads original identity and resolves only the supplied original handle without creating a task', async () => {
  const original = view(), calls = [], resolved = created(original);
  const model = new GenerationHistoryModel({ async getGenerationState() { calls.push('history'); return history([original]); },
    async resolveGenerationRun(handle) { calls.push(handle); return { ok: true, value: resolved }; } });
  await model.load(); assert.deepEqual(calls, []);
  model.available(true); await model.load(); assert.deepEqual(model.snapshot().entries, [original]);
  await model.resolve(original.handle); assert.deepEqual(calls, ['history', original.handle]);
  assert.deepEqual(model.snapshot().entries, [resolved]);
  assert.equal(model.snapshot().entries[0].status.run.status, 'queued');
  assert.equal(model.snapshot().entries[0].status.execution, 'started');
});

test('failure, missing intent or unavailable capability retain the existing view without dispatch replacement', async () => {
  const original = view(), missing = { ...view('missing'), status: null }, calls = [];
  const model = new GenerationHistoryModel({ getGenerationState: async () => history([original, missing]),
    async resolveGenerationRun(handle) { calls.push(handle); throw new Error('private transport details'); } });
  model.available(true); await model.load(); await model.resolve(missing.handle); assert.deepEqual(calls, []);
  await model.resolve(original.handle); assert.equal(model.snapshot().error, 'GENERATION_CHANNEL_UNAVAILABLE');
  assert.deepEqual(model.snapshot().entries, [original, missing]);
  model.available(false); await model.resolve(original.handle); await model.load(); assert.deepEqual(calls, [original.handle]);
});

test('foreign, regressed or substituted observations never replace retained intent and creation receipts', async () => {
  const original = created(view()); let reply;
  const model = new GenerationHistoryModel({ getGenerationState: async () => history([original]),
    resolveGenerationRun: async () => ({ ok: true, value: reply }) });
  model.available(true); await model.load();
  const changes = [
    (item) => { item.handle = 'foreign'; }, (item) => { item.requestId = 'foreign'; },
    (item) => { item.sessionId = 'foreign'; }, (item) => { item.workspaceId = 'foreign'; },
    (item) => { item.status.intent.sha256 = 'b'.repeat(64); }, (item) => { item.status.confirmation_id = null; },
    (item) => { item.status.run.id = 'another_run'; }, (item) => { item.status.run.version++; },
    (item) => { item.status.run.created_at = {}; }, (item) => { item.status.run.created_at = 'invalid'; },
    (item) => { item.status.observation_id = 1; }, (item) => { item.status.execution = 'failed'; },
  ];
  for (const change of changes) {
    reply = structuredClone(original); change(reply); await model.resolve(original.handle);
    assert.equal(model.snapshot().error, 'GENERATION_HISTORY_MISMATCH'); assert.deepEqual(model.snapshot().entries, [original]);
  }
  reply = structuredClone(original); reply.status.instance_id = 'restarted_instance'; reply.status.observation_id = 1;
  await model.resolve(original.handle); assert.deepEqual(model.snapshot().entries, [reply]);
});

test('late load and resolution cannot publish after capability loss or unmount', async () => {
  for (const action of ['load', 'resolve']) {
    const gate = deferred(), original = view(); let reads = 0;
    const model = new GenerationHistoryModel({ getGenerationState: async () => ++reads === 1 && action === 'load' ? gate.promise : history([original]),
      resolveGenerationRun: () => gate.promise });
    model.available(true);
    let pending;
    if (action === 'load') pending = model.load();
    else { await model.load(); pending = model.resolve(original.handle); }
    model.available(false); model.cancel();
    gate.resolve(action === 'load' ? history([original]) : { ok: true, value: created(original) }); await pending;
    assert.deepEqual(model.snapshot().entries, action === 'load' ? [] : [original]);
    assert.equal(model.snapshot().loading, false); assert.equal(model.snapshot().resolving, null);
  }
});

test('an explicit reload during the original read is coalesced and runs only after that read settles', async () => {
  const gate = deferred(), completed = deferred(); let reads = 0, active = 0, peak = 0;
  const model = new GenerationHistoryModel({ async getGenerationState() {
    active++; peak = Math.max(peak, active); reads++;
    if (reads === 1) { const value = await gate.promise; active--; return value; }
    active--; completed.resolve(); return history([view('new')]);
  }, resolveGenerationRun: async () => assert.fail('unexpected resolve') });
  model.available(true); const pending = model.load(); model.cancel();
  await model.load(); await model.load(); assert.equal(reads, 1);
  gate.resolve(history([view('old')])); await pending; await completed.promise;
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(reads, 2); assert.equal(peak, 1); assert.deepEqual(model.snapshot().entries, [view('new')]);
});

test('bounded main snapshots reject duplicates, altered identity and overflow while preserving missing prior records', async () => {
  let response = history([view()]);
  const model = new GenerationHistoryModel({ getGenerationState: async () => response, resolveGenerationRun: async () => assert.fail() });
  model.available(true); await model.load(); response = history([]); await model.load(); assert.equal(model.snapshot().entries.length, 1);
  for (const entries of [[view(), view()], [{ ...view(), requestId: 'changed' }], [{ ...view('new'), requestId: view().requestId }],
    Array.from({ length: 257 }, (_, index) => view(String(index)))]) {
    response = history(entries); await model.load(); assert.equal(model.snapshot().error, 'GENERATION_HISTORY_MISMATCH');
    assert.deepEqual(model.snapshot().entries, [view()]);
  }
});
