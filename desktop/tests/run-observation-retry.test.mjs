import assert from 'node:assert/strict';
import test from 'node:test';
import { setImmediate } from 'node:timers/promises';
import { RunObservationBroker } from '../dist/electron/main/backend/observationBroker.js';
import { BackendHttpError, BackendTransportError } from '../dist/electron/main/backend/httpTransport.js';
import { canRetryRunObservation } from '../dist/electron/shared/runObservation.js';
import { fixtures } from './logical-observation-fixtures.mjs';

const snapshot = fixtures.snapshot;
const selection = { runId: snapshot.run.id, sessionId: snapshot.run.session_id, workspaceId: snapshot.run.workspace_id };
const unavailable = () => new BackendHttpError(503, { error: { code: 'TEMPORARY_UNAVAILABLE', message: 'Unavailable', retryable: true } });
function connect(t) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let failure = unavailable(), current = structuredClone(snapshot);
  const calls = [], streams = [];
  const transport = { observationProtocol: 'logical-observation.v1',
    async request(input) { calls.push(input); if (failure) throw failure; return { status: 200, body: structuredClone(current) }; },
    streamEvents(input, _callback, options) { streams.push(input); options.onOpen?.();
      return new Promise((resolve) => { options.signal.addEventListener('abort', resolve, { once: true }); if (options.signal.aborted) resolve(); }); },
  };
  const owner = new RunObservationBroker(); owner.bind(transport);
  t.after(() => owner.close());
  owner.observe({ subscriptionId: 'original', selection }, (update) => {
    queueMicrotask(() => owner.acknowledge({ subscriptionId: 'original', delivery: update.delivery }));
  });
  return { owner, calls, streams, fail: (value) => { failure = value; }, snapshot: (value) => { current = value; } };
}
async function settle(t, owner, phase) {
  for (let count = 0; count < 12 && owner.state.connection !== phase; count++) {
    await setImmediate();
    if (owner.state.connection !== phase) { t.mock.timers.tick(16_000); await setImmediate(); }
  }
  assert.equal(owner.state.connection, phase);
}

test('retry eligibility includes only exhausted transient reads', () => {
  const state = { connection: 'blocked', stale: true };
  for (const code of ['BACKEND_TIMEOUT', 'BACKEND_NETWORK_ERROR', 'BACKEND_BUSY', 'BACKEND_STREAM_ENDED', 'BACKEND_HTTP_503'])
    assert.equal(canRetryRunObservation({ ...state, error: code }), true);
  for (const code of [null, 'BACKEND_INVALID_RESPONSE', 'BACKEND_DISCONNECTED', 'BACKEND_HTTP_401', 'BACKEND_HTTP_403',
    'BACKEND_HTTP_404', 'BACKEND_HTTP_409', 'BACKEND_HTTP_422', 'BACKEND_REDIRECT_REJECTED', 'OBSERVATION_TIMEOUT'])
    assert.equal(canRetryRunObservation({ ...state, error: code }), false);
  assert.equal(canRetryRunObservation({ ...state, stale: false, error: 'BACKEND_TIMEOUT' }), false);
  assert.equal(canRetryRunObservation({ ...state, connection: 'streaming', error: 'BACKEND_TIMEOUT' }), false);
});

test('exhausted observation restarts only its original read and coalesces repeated clicks', async (t) => {
  const { owner, calls, streams, fail } = connect(t);
  await settle(t, owner, 'blocked'); assert.equal(calls.length, 6);
  fail(null);
  assert.deepEqual(owner.retry(selection), { ok: true });
  assert.deepEqual(owner.retry(selection), { ok: false, code: 'OBSERVATION_RETRY_UNAVAILABLE' });
  await settle(t, owner, 'streaming');
  assert.equal(calls.length, 7); assert.equal(streams.length, 1);
  assert.ok(calls.every((call) => call.operation === 'getRun' && call.id === selection.runId));
  assert.equal(owner.state.snapshot.accounting.limits_ref, snapshot.accounting.limits_ref);
  assert.equal(owner.state.stale, false);
});

test('foreign selection and injected fields cannot restart the retained store', async (t) => {
  const { owner, calls } = connect(t); await settle(t, owner, 'blocked');
  for (const value of [null, {}, { ...selection, url: 'https://elsewhere' }, { ...selection, runId: '../other' }])
    assert.deepEqual(owner.retry(value), { ok: false, code: 'INVALID_OBSERVATION' });
  for (const field of ['runId', 'sessionId', 'workspaceId'])
    assert.deepEqual(owner.retry({ ...selection, [field]: 'other' }), { ok: false, code: 'RUN_SELECTION_CONFLICT' });
  assert.equal(calls.length, 6); owner.resetRenderer();
  assert.deepEqual(owner.retry(selection), { ok: false, code: 'BACKEND_UNAVAILABLE' });
});

test('retry keeps the original logical limits fence and rejects a changed snapshot', async (t) => {
  const fixture = connect(t); fixture.fail(null); await settle(t, fixture.owner, 'streaming');
  fixture.fail(unavailable()); fixture.owner.refresh(); await settle(t, fixture.owner, 'blocked');
  const changed = structuredClone(snapshot); changed.accounting.limits.max_loops += 1;
  fixture.snapshot(changed); fixture.fail(null);
  assert.deepEqual(fixture.owner.retry(selection), { ok: true });
  await settle(t, fixture.owner, 'blocked');
  assert.equal(fixture.owner.state.error, 'BACKEND_INVALID_RESPONSE');
  assert.equal(fixture.owner.state.snapshot.accounting.limits.max_loops, snapshot.accounting.limits.max_loops);
  assert.deepEqual(fixture.owner.retry(selection), { ok: false, code: 'OBSERVATION_RETRY_UNAVAILABLE' });
  assert.equal(fixture.streams.length, 1);
});

test('protocol failure cannot be retried through the new entry', async (t) => {
  const fixture = connect(t); fixture.fail(new BackendTransportError('BACKEND_INVALID_RESPONSE'));
  await settle(t, fixture.owner, 'blocked'); assert.equal(fixture.calls.length, 1);
  assert.deepEqual(fixture.owner.retry(selection), { ok: false, code: 'OBSERVATION_RETRY_UNAVAILABLE' });
});
