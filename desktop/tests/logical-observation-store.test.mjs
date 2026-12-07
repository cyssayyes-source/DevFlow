import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { test } from 'node:test';
import { RunStore } from '../dist/electron/main/backend/runStore.js';
import { RunEventCursor } from '../dist/electron/main/backend/runProjection.js';
import { RunPageIpc } from '../dist/electron/main/backend/runPageIpc.js';
import { BackendHttpError, BackendHttpTransport } from '../dist/electron/main/backend/httpTransport.js';
import { LogicalObservationCodec } from '../dist/electron/main/backend/logicalObservationCodec.js';
import { fixtures, frame, snapshot, selection, accountingEvent, delta } from './logical-observation-fixtures.mjs';

const options = { retryDelayMs: 1, maxRetryDelayMs: 4, maxFailures: 2, refreshDelayMs: 1 };
async function until(predicate) {
  const end = Date.now() + 4000;
  while (!predicate()) { assert.ok(Date.now() < end, 'condition timed out'); await new Promise((resolve) => setTimeout(resolve, 1)); }
}
class Transport {
  observationProtocol = 'logical-observation.v1';
  requests = []; streams = [];
  constructor(value) { this.response = value; }
  async request(request, options) {
    this.requests.push({ request, signal: options.signal });
    return { status: 200, body: typeof this.response === 'function' ? await this.response(request) : structuredClone(this.response) };
  }
  streamEvents(request, callback, options) {
    return new Promise((resolve, reject) => {
      const finish = (error) => { options.signal.removeEventListener('abort', abort); error ? reject(error) : resolve(); };
      const abort = () => finish();
      this.streams.push({ request, callback, signal: options.signal, fail: finish });
      options.signal.addEventListener('abort', abort, { once: true }); options.onOpen?.();
      if (options.signal.aborted) finish();
    });
  }
  emit(event, index = this.streams.length - 1) { this.streams[index].callback(frame(event), structuredClone(event)); }
}
function setup(t, value = snapshot()) {
  const transport = new Transport(value), store = new RunStore(selection(value), transport, options);
  t.after(() => store.close()); store.subscribe(() => {}); return { value, transport, store };
}

test('one cursor consumes contiguous mixed schema2/schema3 events, deduplicates and refuses unknown versions or gaps', () => {
  const value = snapshot(), cursor = new RunEventCursor(value.run.id, 'logical-observation.v1');
  assert.ok(cursor.acceptSnapshot(cursor.beginSnapshot(), value.run));
  for (const event of [accountingEvent(value, 11), delta(value, 12), accountingEvent(value, 13)]) {
    assert.equal(cursor.reduce(frame(event), event, [], (state) => [...state, event.seq]).kind, 'applied');
    assert.equal(cursor.reduce(frame(event), event, [], () => { throw new Error('duplicate applied'); }).kind, 'duplicate');
  }
  const skipped = accountingEvent(value, 15);
  assert.deepEqual(cursor.reduce(frame(skipped), skipped, [], () => []), { kind: 'refresh', reason: 'sequence_gap' });
  assert.equal(cursor.lastEventSequence, 13);
  for (const event of [{ ...accountingEvent(value), schema_version: 4 }, { ...accountingEvent(value), type: 'future.event' }, fixtures.events['budget.updated']]) {
    const fresh = new RunEventCursor(value.run.id, 'logical-observation.v1');
    fresh.acceptSnapshot(fresh.beginSnapshot(), value.run);
    assert.equal(fresh.reduce(frame(event), event, [], () => []).reason, 'unsupported_event');
  }
});

test('accounting and message events retain one stream and immutable past facts without fabricated budgets', async (t) => {
  const { store, value, transport } = setup(t);
  await until(() => transport.streams.length === 1);
  const before = store.state, event = accountingEvent(value);
  event.payload.consumed.tokens += 20; event.payload.consumed.model_attempts += 1;
  transport.emit(event);
  const updated = store.state;
  assert.equal(updated.snapshot.accounting.consumed.tokens, before.snapshot.accounting.consumed.tokens + 20);
  assert.equal(updated.snapshot.run.last_event_seq, 11);
  assert.equal(updated.snapshot.run.status, before.snapshot.run.status);
  assert.equal('budget' in updated.snapshot, false);
  assert.ok(Object.isFrozen(updated.snapshot.accounting.consumed));
  transport.emit(event); assert.equal(store.state, updated);
  transport.emit(delta(value, 12));
  assert.equal(store.state.snapshot.messages.items[0].content, 'AB');
  assert.equal(store.state.snapshot.accounting, updated.snapshot.accounting);
  assert.equal(before.snapshot.messages.items[0].content, 'A');
  assert.equal(transport.requests.length, 1);
});

for (const field of ['run_id', 'limits_ref', 'max_loops']) test(`accounting ${field} substitution blocks instead of replacing original facts`, async (t) => {
  const { store, value, transport } = setup(t);
  await until(() => transport.streams.length === 1);
  const event = accountingEvent(value);
  if (field === 'max_loops') event.payload.limits.max_loops += 1;
  else event.payload[field] = field === 'limits_ref' ? 'f'.repeat(64) : 'foreign';
  transport.emit(event);
  assert.equal(store.state.stale, true);
  await until(() => store.state.connection === 'blocked');
  assert.deepEqual(store.state.snapshot.accounting, value.accounting);
  assert.equal(store.state.stale, true); assert.equal(transport.streams.length, 1);
});

test('new Run version refreshes all facts before publication; 410 restarts at the new snapshot sequence', async (t) => {
  const { store, value, transport } = setup(t);
  await until(() => transport.streams.length === 1);
  const event = accountingEvent(value); event.run_version += 1; event.payload.reserved.tokens = 0;
  transport.response = { ...snapshot(11), run: { ...value.run, version: event.run_version, last_event_seq: 11 }, accounting: event.payload };
  transport.emit(event);
  assert.deepEqual(store.state.snapshot.accounting, value.accounting);
  await until(() => transport.streams.length === 2);
  assert.equal(store.state.snapshot.run.version, event.run_version);
  assert.equal(store.state.snapshot.accounting.reserved.tokens, 0);
  transport.response = { ...transport.response, run: { ...transport.response.run, last_event_seq: 20 } };
  transport.streams[1].fail(new BackendHttpError(410, {}));
  await until(() => transport.streams.length === 3);
  assert.equal(transport.streams[2].request.afterSequence, 20);
});

test('a gap requires the authoritative floor and unknown events require protocol review', async (t) => {
  const { store, value, transport } = setup(t);
  await until(() => transport.streams.length === 1);
  transport.response = snapshot(12); transport.emit(accountingEvent(value, 12));
  assert.equal(store.state.stale, true);
  await until(() => transport.streams.length === 2);
  assert.equal(transport.streams[1].request.afterSequence, 12);
  transport.emit({ ...accountingEvent(value, 13), type: 'unknown' });
  await until(() => store.state.connection === 'blocked');
  assert.equal(store.state.snapshot.run.last_event_seq, 12);
});

test('refresh cannot replace the original immutable limits or switch snapshot mode', async (t) => {
  const { store, value, transport } = setup(t);
  await until(() => transport.streams.length === 1);
  transport.response = snapshot(11); transport.response.accounting.limits.max_loops += 1;
  store.refresh(); await until(() => store.state.connection === 'blocked');
  assert.equal(store.state.snapshot.accounting.limits.max_loops, value.accounting.limits.max_loops);
  transport.response = fixtures.http.getRun.response;
  store.retry(); await until(() => store.state.connection === 'blocked' && transport.requests.length === 3);
  assert.equal(store.state.snapshot.contract_version, 'logical-observation.v1');
});

test('selection retirement suppresses late snapshots and old stream callbacks', async (t) => {
  const { store, value, transport } = setup(t);
  await until(() => transport.streams.length === 1);
  let done;
  transport.response = () => new Promise((resolve) => { done = resolve; });
  store.refresh(); await until(() => done);
  const closing = store.close(); done(snapshot(20)); await closing;
  transport.emit(accountingEvent(value));
  assert.equal(store.state.connection, 'closed');
  assert.equal(store.state.snapshot.run.last_event_seq, 10);
  assert.ok(transport.requests.at(-1).signal.aborted);
});

test('real loopback HTTP/SSE reads only logical observation routes and consumes split mixed frames', async (t) => {
  const value = snapshot(), events = [accountingEvent(value, 11), delta(value, 12)], seen = [];
  const server = createServer((request, response) => {
    seen.push(request.url); assert.equal(request.headers.authorization, `Bearer ${'a'.repeat(64)}`);
    if (request.url.includes('/events?')) {
      response.writeHead(200, { 'content-type': 'text/event-stream' });
      const wire = events.map((event) => `id: ${frame(event).id}\nevent: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`).join('');
      response.write(wire.slice(0, 41)); response.write(wire.slice(41));
    } else { response.writeHead(200, { 'content-type': 'application/json' }); response.end(JSON.stringify(value)); }
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const transport = new BackendHttpTransport({ host: '127.0.0.1', port: server.address().port, token: 'a'.repeat(64) },
    new LogicalObservationCodec(), { observationProtocol: 'logical-observation.v1' });
  const store = new RunStore(selection(value), transport, options);
  t.after(async () => { await store.close(); transport.disconnect(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); });
  store.subscribe(() => {}); await until(() => store.state.snapshot?.run.last_event_seq === 12);
  assert.equal(store.state.snapshot.messages.items[0].content, 'AB');
  assert.deepEqual(seen, [`/logical-observation/v1/runs/${value.run.id}`, `/logical-observation/v1/runs/${value.run.id}/events?after_seq=10`]);
});

test('logical paging keeps main cursors, rechecks original snapshots and rejects changed or late pages', async (t) => {
  const value = snapshot(); value.next_tools_cursor = 'original_cursor'; value.messages.next_cursor = value.messages.items[0].id;
  const state = { selection: selection(value), snapshot: value, connection: 'streaming', stale: false, error: null };
  const sender = {}, handlers = new Map(), seen = [];
  let respond = async (request) => request.operation === 'listMessages'
    ? { items: [{ ...value.messages.items[0], id: 'next_message' }], next_cursor: null }
    : { ...value, next_tools_cursor: null };
  const transport = { observationProtocol: 'logical-observation.v1', request: async (request, options) => {
    seen.push({ request, options }); return { status: 200, body: await respond(request) };
  } };
  const owner = new RunPageIpc({ handle: (name, handler) => handlers.set(name, handler), removeHandler: (name) => handlers.delete(name) },
    (event) => event === sender, () => state);
  owner.bind(transport); t.after(() => owner.close());
  const base = { runId: value.run.id, version: value.run.version, sequence: value.run.last_event_seq, direction: 'next', page: 0 };
  const invoke = (request) => handlers.get('backend:read-run-page')(sender, { ...base, ...request });
  assert.equal((await invoke({ collection: 'tools' })).ok, true);
  assert.deepEqual(seen[0].request.query, { tools_cursor: 'original_cursor', limit: 50 });
  const messages = await invoke({ collection: 'messages' });
  assert.equal(messages.ok, true); assert.equal(messages.value.items[0].id, 'next_message');
  assert.deepEqual(seen.slice(1).map(({ request }) => request.operation), ['listMessages', 'getRun']);
  await invoke({ collection: 'tools', direction: 'first' });
  respond = async () => ({ ...value, run: { ...value.run, last_event_seq: 11 }, next_tools_cursor: null });
  assert.equal((await invoke({ collection: 'tools' })).code, 'RUN_PAGE_CHANGED');
  let done;
  respond = () => new Promise((resolve) => { done = resolve; });
  const pending = invoke({ collection: 'tools' });
  await until(() => done); owner.resetRenderer(); done({ ...value, next_tools_cursor: null });
  assert.equal((await pending).code, 'RUN_PAGE_INTERRUPTED');
  assert.ok(seen.at(-1).options.signal.aborted);
});
