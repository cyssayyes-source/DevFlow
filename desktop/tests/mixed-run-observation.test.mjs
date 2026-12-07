import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { test } from 'node:test';
import { RunStore } from '../dist/electron/main/backend/runStore.js';
import { RunObservationBroker } from '../dist/electron/main/backend/observationBroker.js';
import { RunPageIpc } from '../dist/electron/main/backend/runPageIpc.js';
import { BackendHttpError, BackendHttpTransport } from '../dist/electron/main/backend/httpTransport.js';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';
import { LogicalObservationCodec } from '../dist/electron/main/backend/logicalObservationCodec.js';
import { fixtures, snapshot, selection, frame, accountingEvent } from './logical-observation-fixtures.mjs';

const options = { retryDelayMs: 1, maxRetryDelayMs: 2, maxFailures: 1, refreshDelayMs: 1 };
const mismatch = () => new BackendHttpError(409, { request_id: 'original_request', error: {
  code: 'RUN_OBSERVATION_PROTOCOL_MISMATCH', message: 'Mode differs', retryable: false, details: {} } });
const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };
const legacy = (value) => { const result = structuredClone(value); delete result.accounting; delete result.contract_version;
  result.budget = structuredClone(fixtures.http.getRun.response.budget); return result; };
async function until(predicate) {
  const deadline = Date.now() + 4000;
  while (!predicate()) { assert.ok(Date.now() < deadline, 'condition timed out'); await new Promise((resolve) => setTimeout(resolve, 1)); }
}
class Transport {
  requests = []; streams = [];
  constructor(protocol, response) { this.observationProtocol = protocol; this.response = response; }
  async request(request, options) {
    this.requests.push(request);
    const body = typeof this.response === 'function' ? await this.response(request, options) : this.response;
    return { status: 200, body: structuredClone(body) };
  }
  streamEvents(request, callback, options) {
    this.streams.push({ request, callback, options }); options.onOpen?.();
    return new Promise((resolve) => { options.signal.addEventListener('abort', resolve, { once: true }); if (options.signal.aborted) resolve(); });
  }
}
function setup(t, primary, alternative, value = snapshot()) {
  const store = new RunStore(selection(value), primary, options, alternative);
  t.after(() => store.close()); store.subscribe(() => {}); return store;
}

for (const protocol of ['frozen-v2', 'logical-observation.v1']) test(`original ${protocol} history selects one alternative domain then fixes refresh and SSE`, async (t) => {
  const value = protocol === 'frozen-v2' ? legacy(snapshot()) : snapshot();
  const primary = new Transport(protocol === 'frozen-v2' ? 'logical-observation.v1' : 'frozen-v2', () => { throw mismatch(); });
  const alternate = new Transport(protocol, value), store = setup(t, primary, alternate, value);
  assert.equal(store.transport, undefined);
  await until(() => alternate.streams.length === 1);
  assert.equal(store.transport, alternate); assert.deepEqual(store.state.snapshot, value);
  assert.equal(primary.requests.length, 1); assert.equal(primary.streams.length, 0);
  assert.equal(alternate.streams[0].request.afterSequence, value.run.last_event_seq);
  store.refresh(); await until(() => alternate.streams.length === 2);
  assert.equal(primary.requests.length, 1); assert.equal(alternate.requests.length, 2);
  assert.equal(alternate.streams[0].options.signal.aborted, true);
  alternate.response = () => { throw mismatch(); };
  store.refresh(); await until(() => store.state.connection === 'blocked');
  assert.equal(primary.requests.length, 1); assert.equal(store.transport, alternate);
  assert.deepEqual(store.state.snapshot, value);
});

test('a successful first snapshot fixes its own protocol without consulting the other domain', async (t) => {
  const value = snapshot(), primary = new Transport('logical-observation.v1', value), alternate = new Transport('frozen-v2', legacy(value));
  const store = setup(t, primary, alternate); await until(() => primary.streams.length === 1);
  primary.response = () => { throw mismatch(); }; store.refresh();
  await until(() => store.state.connection === 'blocked');
  assert.equal(alternate.requests.length, 0); assert.equal(store.transport, primary);
});

test('other status errors, malformed mismatch documents and undeclared alternatives never switch domains', async (t) => {
  for (const error of [new BackendHttpError(409, { request_id: 'original_request', error: { code: 'SNAPSHOT_CHANGED', message: 'Changed', retryable: false, details: {} } }),
    new BackendHttpError(503, mismatch().body), new BackendHttpError(409, { error: { code: 'RUN_OBSERVATION_PROTOCOL_MISMATCH' } }),
    new Error('network unavailable')]) {
    const primary = new Transport('logical-observation.v1', () => { throw error; });
    const alternate = new Transport('frozen-v2', legacy(snapshot())), store = setup(t, primary, alternate);
    await until(() => store.state.connection === 'blocked');
    assert.equal(alternate.requests.length, 0); assert.equal(store.state.snapshot, null); assert.equal(store.transport, undefined);
  }
  const primary = new Transport('logical-observation.v1', () => { throw mismatch(); }), store = setup(t, primary);
  await until(() => store.state.connection === 'blocked'); assert.equal(primary.requests.length, 1);
});

test('a failing alternate is consulted once and cannot be bounced between protocols by refresh', async (t) => {
  for (const failure of [mismatch(), new Error('lost reply')]) {
    const primary = new Transport('logical-observation.v1', () => { throw mismatch(); });
    const alternate = new Transport('frozen-v2', () => { throw failure; }), store = setup(t, primary, alternate);
    await until(() => store.state.connection === 'blocked');
    store.refresh(); await until(() => store.state.connection === 'blocked');
    assert.equal(primary.requests.length, 1); assert.equal(alternate.requests.length, 1);
    assert.equal(store.transport, undefined); assert.equal(alternate.streams.length, 0);
  }
});

test('alternate snapshots must validate original Run Session Workspace and exact protocol before installation', async (t) => {
  for (const field of ['id', 'session_id', 'workspace_id', 'protocol']) {
    const value = legacy(snapshot());
    if (field !== 'protocol') value.run[field] = 'foreign';
    const primary = new Transport('logical-observation.v1', () => { throw mismatch(); });
    const alternate = new Transport('frozen-v2', field === 'protocol' ? snapshot() : value), store = setup(t, primary, alternate);
    await until(() => store.state.connection === 'blocked');
    assert.equal(store.state.snapshot, null); assert.equal(store.transport, undefined); assert.equal(alternate.streams.length, 0);
  }
});

test('late alternate results after original selection closure never install a transport or publish facts', async (t) => {
  const hold = deferred(), primary = new Transport('frozen-v2', () => { throw mismatch(); });
  const alternate = new Transport('logical-observation.v1', () => hold.promise), store = setup(t, primary, alternate);
  await until(() => alternate.requests.length === 1);
  const closing = store.close(); hold.resolve(snapshot()); await closing;
  assert.equal(store.transport, undefined); assert.equal(store.state.snapshot, null); assert.equal(alternate.streams.length, 0);
});

test('unknown events stay blocked in the chosen original protocol and never consult the other domain', async (t) => {
  const value = snapshot(), primary = new Transport('logical-observation.v1', value), alternate = new Transport('frozen-v2', legacy(value));
  const store = setup(t, primary, alternate); await until(() => primary.streams.length === 1);
  const event = { ...accountingEvent(value), type: 'future.unknown' };
  primary.streams[0].callback(frame(event), event);
  await until(() => store.state.connection === 'blocked');
  assert.equal(alternate.requests.length, 0); assert.equal(primary.streams.length, 1);
  assert.equal(store.state.snapshot.run.last_event_seq, value.run.last_event_seq);
});

test('paging follows the original broker-selected protocol across legacy and logical selections', async (t) => {
  const value = snapshot(); value.next_tools_cursor = 'tools_next';
  const current = { logical: false };
  const modern = new Transport('logical-observation.v1', (request) => {
    if (!current.logical) throw mismatch();
    return { ...value, next_tools_cursor: request.query ? null : 'tools_next' };
  });
  const old = new Transport('frozen-v2', (request) => ({ ...legacy(value), next_tools_cursor: request.query ? null : 'tools_next' }));
  const broker = new RunObservationBroker(); broker.bind(modern, old); t.after(() => broker.close());
  const handlers = new Map(), sender = {}, pages = new RunPageIpc({ handle: (name, fn) => handlers.set(name, fn), removeHandler() {} },
    (event) => event === sender, () => broker.state);
  pages.bind(() => broker.transport); t.after(() => pages.close());
  const read = () => handlers.get('backend:read-run-page')(sender, { runId: value.run.id, version: value.run.version,
    sequence: value.run.last_event_seq, collection: 'tools', direction: 'next', page: 0 });
  assert.equal((await read()).code, 'RUN_PAGE_UNAVAILABLE');
  for (const logical of [false, true]) {
    current.logical = logical;
    broker.observe({ subscriptionId: 'original', selection: selection(value) }, () => {});
    await until(() => broker.state?.connection === 'streaming');
    const chosen = logical ? modern : old;
    assert.equal(broker.transport, chosen);
    const result = await read(); assert.equal(result.ok, true, JSON.stringify(result));
    assert.equal(result.value.page, 1); assert.equal(result.value.hasMore, false);
    assert.ok(chosen.requests.at(-1).query.tools_cursor);
    broker.resetRenderer(); pages.resetRenderer(); assert.equal(broker.transport, undefined);
  }
});

test('a page cannot publish after its main-held observation connection changes', async (t) => {
  const value = snapshot(); value.next_tools_cursor = 'tools_next';
  const held = deferred(), original = new Transport('logical-observation.v1', () => held.promise);
  let connection = original;
  const state = { selection: selection(value), snapshot: value, stale: false }, handlers = new Map();
  const pages = new RunPageIpc({ handle: (name, fn) => handlers.set(name, fn), removeHandler() {} }, () => true, () => state);
  pages.bind(() => connection); t.after(() => pages.close());
  const pending = handlers.get('backend:read-run-page')({}, { runId: value.run.id, version: value.run.version,
    sequence: value.run.last_event_seq, collection: 'tools', direction: 'next', page: 0 });
  await until(() => original.requests.length === 1);
  connection = new Transport('logical-observation.v1', value); held.resolve({ ...value, next_tools_cursor: null });
  assert.equal((await pending).code, 'RUN_PAGE_CHANGED');
});

test('actual loopback HTTP selects legacy history once and opens only its original SSE route', async (t) => {
  const value = legacy(snapshot()), calls = [], token = 'aa'.repeat(32);
  const server = createServer((request, response) => {
    assert.equal(request.headers.authorization, `Bearer ${token}`); calls.push(request.url);
    if (request.url.startsWith('/logical-observation/')) {
      response.writeHead(409, { 'content-type': 'application/json' }); response.end(JSON.stringify(mismatch().body));
    } else if (request.url.includes('/events?')) {
      response.writeHead(200, { 'content-type': 'text/event-stream' }); response.write(': original\n\n');
    } else { response.writeHead(200, { 'content-type': 'application/json' }); response.end(JSON.stringify(value)); }
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const binding = { host: '127.0.0.1', port: server.address().port, token };
  const modern = new BackendHttpTransport(binding, new LogicalObservationCodec(), { observationProtocol: 'logical-observation.v1' });
  const old = new BackendHttpTransport(binding, new FrozenV2BackendContractCodec());
  const store = new RunStore(selection(value), modern, options, old);
  t.after(async () => { await store.close(); modern.disconnect(); old.disconnect(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); });
  store.subscribe(() => {}); await until(() => store.state.connection === 'streaming');
  assert.deepEqual(calls, [`/logical-observation/v1/runs/${value.run.id}`, `/api/v2/runs/${value.run.id}`,
    `/api/v2/runs/${value.run.id}/events?after_seq=${value.run.last_event_seq}`]);
  assert.deepEqual(store.state.snapshot, value); assert.equal(store.transport, old);
});
