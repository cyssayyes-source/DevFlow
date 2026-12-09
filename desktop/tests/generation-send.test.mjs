import assert from 'node:assert/strict';
import test from 'node:test';
import { GenerationSendModel } from '../src/renderer/features/workbench/generationSendModel.ts';
import { GenerationHistoryModel } from '../src/renderer/features/workbench/generationHistoryModel.ts';
import { status, run } from './generation-fixtures.mjs';
import { record } from './logical-profile-fixtures.mjs';

const context = { workspaceId: 'workspace_one', sessionId: 'session_one', selectionKey: 'model_one', available: true, currentRun: null, archived: false };
const tick = () => new Promise((resolve) => setImmediate(resolve));
const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };
const view = (input, outcome = 'observed') => ({ requestId: input.requestId, handle: `handle_${input.requestId}`,
  workspaceId: context.workspaceId, sessionId: context.sessionId, outcome, status: outcome === 'unknown' ? status() : {
    ...status(), state: 'consumed', confirmable: false, run: run(), authorization: 'active', credential_state: 'installed',
    worker_state: 'finished', execution: 'started', observation_id: 2, confirmation_id: 'confirmation_one' } });
async function fixture() {
  const calls = [], state = { entries: [], send: null, invalidate: null, synchronize: null, historyError: false };
  const bridge = {
    async invalidateGenerationSelection() { calls.push(['invalidate']); return state.invalidate ? state.invalidate() : { ok: true, value: null }; },
    async getGenerationState() { calls.push(['history']); return state.historyError ? { ok: false, code: 'GENERATION_BUSY' }
      : { ok: true, value: { profiles: [], mutations: [], attempts: structuredClone(state.entries) } }; },
    async selectGenerationWorkspace(input) { calls.push(['select', input]); return { ok: true, value: { selectionId: 'selection_one' } }; },
    async sendGenerationRun(input) { calls.push(['send', structuredClone(input)]);
      if (state.send) return state.send(input);
      const result = view(input); state.entries.push(result); return { ok: true, value: result }; },
    async resolveGenerationRun(handle) { calls.push(['resolve', handle]);
      const index = state.entries.findIndex((entry) => entry.handle === handle);
      state.entries[index] = view({ requestId: state.entries[index].requestId });
      return { ok: true, value: structuredClone(state.entries[index]) }; },
  };
  const configuration = { subscribe: () => () => {}, snapshot: () => ({ phase: 'ready', busy: false, profile: { record: record(), credential: {} }, code: null }),
    async synchronize() { calls.push(['configuration']); await state.synchronize?.(); } };
  const history = new GenerationHistoryModel(bridge); history.available(true);
  let keys = 0;
  const model = new GenerationSendModel(bridge, configuration, history, () => `request_${++keys}`);
  model.select(context); await tick();
  return { model, history, calls, state, bridge, configuration };
}
const count = (fixture, operation) => fixture.calls.filter(([value]) => value === operation).length;

test('selection invalidation refreshes an interrupted original history read without sending or retrying commands', async () => {
  const f = await fixture(), held = deferred(); let reads = 0;
  f.bridge.getGenerationState = async () => ++reads === 1 ? held.promise
    : { ok: true, value: { profiles: [], mutations: [], attempts: [] } };
  const initial = f.history.load();
  f.model.select({ ...context, sessionId: 'session_two' }); await tick();
  held.resolve({ ok: false, code: 'GENERATION_DOCUMENT_CHANGED' });
  await initial; await tick();
  assert.equal(reads, 2); assert.equal(f.history.snapshot().error, null);
  assert.equal(f.model.block(2), null); assert.equal(count(f, 'send'), 0); assert.equal(count(f, 'select'), 0);
});

test('single Send preserves exact text/loops and only an observed receipt can select the created Run', async () => {
  const f = await fixture(), gate = deferred(); f.state.synchronize = () => gate.promise;
  const original = f.model.send('  original text\n', 7);
  assert.deepEqual(f.model.localSend(context.workspaceId, context.sessionId), {
    workspaceId: context.workspaceId, sessionId: context.sessionId, text: '  original text\n',
    startedAt: f.model.localSend(context.workspaceId, context.sessionId).startedAt,
    requestId: null, phase: 'preparing', runId: null,
  });
  assert.equal(f.model.localSend(context.workspaceId, 'another_session'), null);
  assert.equal(await f.model.send('replacement', 9), null);
  gate.resolve();
  assert.deepEqual(await original, { workspaceId: context.workspaceId, sessionId: context.sessionId, runId: 'run_one', text: '  original text\n', sourceMessageIds: [] });
  assert.equal(count(f, 'send'), 1);
  assert.equal(f.model.localSend(context.workspaceId, context.sessionId).phase, 'created');
  assert.deepEqual(f.calls.find(([name]) => name === 'send')[1], { requestId: 'request_1', selectionId: 'selection_one',
    configId: 'config_one', text: '  original text\n', maxLoops: 7, sourceMessageIds: [] });
  assert.equal(f.model.block(7), 'GENERATION_RUN_REFRESH_REQUIRED');
  f.model.select({ ...context, currentRun: run() }); await tick(); assert.equal(f.model.block(7), 'GENERATION_RUN_ACTIVE');
  f.model.select({ ...context, currentRun: { ...run(), status: 'succeeded' } }); assert.equal(f.model.block(7), null);
  assert.equal(await f.model.resolve(), null, 'A repeated receipt cannot clear a new draft a second time');
});

test('lost IPC acknowledgement reads original main attempt then resolves without a second Send', async () => {
  const f = await fixture(); f.state.send = async (input) => { f.state.entries.push(view(input, 'unknown')); throw new Error('lost reply'); };
  assert.equal(await f.model.send('original', 3), null);
  assert.equal(f.model.block(3), 'GENERATION_RESOLVE_REQUIRED');
  assert.equal(await f.model.send('changed', 4), null);
  const result = await f.model.resolve(); assert.equal(result.runId, 'run_one'); assert.equal(result.text, 'original');
  assert.equal(count(f, 'send'), 1); assert.deepEqual(f.calls.find(([name]) => name === 'resolve'), ['resolve', 'handle_request_1']);
});

test('restored unknown history blocks new sends and never reconstructs a missing original draft', async () => {
  const f = await fixture(); f.state.entries.push(view({ requestId: 'restored' }, 'unknown')); await f.history.load();
  assert.equal(f.model.block(2), 'GENERATION_RESOLVE_REQUIRED');
  assert.equal(await f.model.send('replacement', 2), null);
  assert.deepEqual(await f.model.resolve(), { workspaceId: context.workspaceId, sessionId: context.sessionId, runId: 'run_one', text: null, sourceMessageIds: null }); assert.equal(count(f, 'send'), 0);
  assert.equal(f.history.snapshot().entries[0].status.run.id, 'run_one');
});

test('conversation/model change invalidates before pending preparation can continue and cannot select a late Run', async () => {
  for (const during of ['configuration', 'send']) {
    const f = await fixture(), entered = deferred(), release = deferred();
    if (during === 'configuration') f.state.synchronize = async () => { entered.resolve(); await release.promise; };
    else f.state.send = async (input) => { entered.resolve(); await release.promise;
      const result = view(input); f.state.entries.push(result); return { ok: true, value: result }; };
    const sending = f.model.send('original', 2); await entered.promise;
    f.model.select({ ...context, sessionId: 'session_two', selectionKey: 'other_model' });
    release.resolve(); assert.equal(await sending, null); await tick();
    assert.equal(count(f, 'invalidate'), 2); assert.equal(count(f, 'send'), during === 'send' ? 1 : 0);
    assert.equal(f.model.block(2), null);
    if (during === 'send') assert.equal(f.history.snapshot().entries[0].sessionId, 'session_one');
  }
});

test('invalidation acknowledgement is a barrier; failure cannot be replaced by a new selection/Send', async () => {
  const f = await fixture(), release = deferred(); f.state.invalidate = () => release.promise;
  f.model.select({ ...context, selectionKey: 'changed' });
  assert.equal(f.model.block(2), 'GENERATION_BUSY'); assert.equal(await f.model.send('text', 2), null);
  release.resolve({ ok: false, code: 'GENERATION_CHANNEL_UNAVAILABLE' }); await tick();
  assert.equal(await f.model.send('text', 2), null); assert.equal(count(f, 'send'), 0);
});

test('unmount invalidates the selection without discarding pending history', async () => {
  const f = await fixture(); f.state.entries.push(view({ requestId: 'original' }, 'unknown')); await f.history.load();
  f.model.select(null); await tick();
  assert.equal(f.model.block(2), 'GENERATION_UNAVAILABLE'); assert.equal(count(f, 'invalidate'), 2);
  assert.equal(f.history.snapshot().entries[0].requestId, 'original');
});

test('a new authenticated current Run or archive while configuration waits stops the original Send', async () => {
  for (const change of [{ currentRun: run() }, { archived: true }]) {
    const f = await fixture(), entered = deferred(), release = deferred();
    f.state.synchronize = async () => { entered.resolve(); await release.promise; };
    const pending = f.model.send('text', 4); await entered.promise;
    f.model.select({ ...context, ...change }); release.resolve();
    assert.equal(await pending, null); assert.equal(count(f, 'send'), 0); assert.equal(count(f, 'invalidate'), 2);
  }
});

test('invalid loops, active current Run, archive, and oversize UTF8 cannot dispatch', async () => {
  const f = await fixture();
  for (const loops of [null, 0, -1, 1.5, Number.MAX_SAFE_INTEGER + 1]) assert.equal(await f.model.send('text', loops), null);
  f.model.select({ ...context, currentRun: run() }); assert.equal(await f.model.send('text', 2), null);
  f.model.select({ ...context, archived: true }); assert.equal(await f.model.send('text', 2), null);
  f.model.select(context); await tick(); assert.equal(await f.model.send('\u6587'.repeat(8000), 2), null);
  assert.equal(f.model.code, 'GENERATION_REQUEST_TOO_LARGE'); assert.equal(count(f, 'send'), 0);
});

test('foreign successful reply remains unknown and cannot replace the original request', async () => {
  const f = await fixture(); f.state.send = async (input) => ({ ok: true, value: { ...view(input), sessionId: 'other' } });
  assert.equal(await f.model.send('text', 2), null); assert.equal(f.model.code, 'GENERATION_HISTORY_MISMATCH');
  assert.equal(f.history.snapshot().entries.length, 0); assert.equal(f.model.block(2), 'GENERATION_RESOLVE_REQUIRED');
  assert.equal(await f.model.send('text', 2), null); assert.equal(count(f, 'send'), 1);
});

test('missing prepare receipt or failed history lookup never permits substitute sends', async () => {
  const f = await fixture(); f.state.send = async () => { throw new Error('lost'); };
  await f.model.send('text', 2); assert.equal(f.model.block(2), 'GENERATION_RESOLVE_REQUIRED');
  await f.model.resolve(); assert.equal(f.model.block(2), 'GENERATION_RESOLVE_REQUIRED');
  f.state.historyError = true; await f.model.resolve(); assert.equal(count(f, 'send'), 1); assert.equal(count(f, 'resolve'), 0);
});

test('definite pre-dispatch refusal with complete main history allows a later explicit Send', async () => {
  const f = await fixture(); f.state.send = async () => ({ ok: false, code: 'GENERATION_BUSY' });
  await f.model.send('text', 2); assert.equal(f.model.block(2), null);
  f.state.send = null; assert.equal((await f.model.send('text', 2)).runId, 'run_one');
  assert.equal(count(f, 'send'), 2);
});

test('Send freezes ordered source IDs before asynchronous metadata work and resolves only that original choice', async () => {
  const f = await fixture(), entered = deferred(), release = deferred();
  f.state.synchronize = async () => { entered.resolve(); await release.promise; };
  f.state.send = async (input) => { f.state.entries.push(view(input, 'unknown')); throw new Error('lost'); };
  const selected = ['message_result', 'message_initial'];
  const pending = f.model.send('Use selected history', 3, selected);
  await entered.promise; selected.splice(0, selected.length, 'replacement'); release.resolve();
  assert.equal(await pending, null);
  assert.deepEqual(f.calls.find(([name]) => name === 'send')[1].sourceMessageIds, ['message_result', 'message_initial']);
  assert.equal(await f.model.send('replacement', 3, ['replacement']), null);
  assert.deepEqual((await f.model.resolve()).sourceMessageIds, ['message_result', 'message_initial']);
  assert.equal(count(f, 'send'), 1);
});

test('invalid, duplicate and excessive source IDs refuse before workspace or generation dispatch', async () => {
  const f = await fixture();
  for (const sources of [['same', 'same'], ['../message'], [''], [null], Array.from({ length: 101 }, (_, i) => `message_${i}`)]) {
    assert.equal(await f.model.send('task', 3, sources), null); assert.equal(f.model.code, 'GENERATION_SOURCES_INVALID');
  }
  assert.equal(count(f, 'select'), 0); assert.equal(count(f, 'send'), 0);
});
