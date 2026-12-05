import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { createServer } from 'node:http';
import { once } from 'node:events';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { RunStore } from '../dist/electron/main/backend/runStore.js';
import { BackendHttpError, BackendHttpTransport, BackendTransportError } from '../dist/electron/main/backend/httpTransport.js';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';

const root = fileURLToPath(new URL('../../', import.meta.url));
const candidate = path.join(root, '.venv-contracts', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const fixtures = JSON.parse(execFileSync(process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python'),
  [path.join(root, 'desktop/tests/backend-codec-reference.py'), '--fixtures'], {
    cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1' }, maxBuffer: 16 * 1024 * 1024,
  }));
const codec = new FrozenV2BackendContractCodec();
const clone = (value) => structuredClone(value);
const options = { retryDelayMs: 1, maxRetryDelayMs: 4, maxFailures: 3, refreshDelayMs: 1 };
const framing = (event) => ({ id: `${event.run_id}:${event.seq}`, event: event.type, data: JSON.stringify(event) });

function snapshot(sequence = 10) {
  const value = clone(fixtures.http.getRun.response);
  value.question = null;
  Object.assign(value.run, { status: 'running', blocking_question_id: null, last_event_seq: sequence });
  Object.assign(value.messages.items[0], { status: 'draft', content: 'A', content_offset: 1 });
  codec.validateResponse('getRun', 200, value);
  return value;
}

function delta(value, text = '\u{1f600}\u4e2d', changes = {}) {
  const message = value.messages.items[0];
  const event = clone(fixtures.events['message.delta']);
  Object.assign(event, { run_id: value.run.id, seq: value.run.last_event_seq + 1, run_version: value.run.version });
  Object.assign(event.payload, { message_id: message.id, message_version: message.version + 1,
    start_offset: message.content_offset, end_offset: message.content_offset + [...text].length, text });
  for (const key of ['context_revision', 'based_input_seq', 'source_model_step_id', 'source_attempt_id',
    'source_input_entry_id', 'usage_class', 'superseded_reason']) event.payload[key] = message[key];
  Object.assign(event, changes);
  codec.validateEvent(framing(event), event);
  return event;
}

function selection(value) {
  return { runId: value.run.id, sessionId: value.run.session_id, workspaceId: value.run.workspace_id };
}

async function until(predicate) {
  const end = Date.now() + 2000;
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

class Transport {
  requests = [];
  streams = [];
  response;
  constructor(value) { this.response = value; }
  async request(request, options) {
    this.requests.push({ request, signal: options.signal });
    return { status: 200, body: typeof this.response === 'function' ? await this.response() : clone(this.response) };
  }
  streamEvents(request, callback, options) {
    return new Promise((resolve, reject) => {
      const stream = { request, callback, signal: options.signal,
        end: () => { options.signal.removeEventListener('abort', stream.end); resolve(); },
        fail: (error) => { options.signal.removeEventListener('abort', stream.end); reject(error); } };
      this.streams.push(stream);
      options.signal.addEventListener('abort', stream.end, { once: true });
      options.onOpen?.();
      if (options.signal.aborted) stream.end();
    });
  }
  emit(event, index = this.streams.length - 1) { this.streams[index].callback(framing(event), clone(event)); }
}

function setup(t, value = snapshot(), transport = new Transport(value)) {
  const store = new RunStore(selection(value), transport, options);
  t.after(() => store.close());
  return { store, transport, value };
}

test('one snapshot precedes a shared stream, including repeated listeners; final unsubscribe aborts it', async (t) => {
  const { store, transport, value } = setup(t);
  const listener = () => {};
  const first = store.subscribe(listener);
  const second = store.subscribe(listener);
  await until(() => transport.streams.length === 1);
  assert.equal(transport.requests.length, 1);
  assert.deepEqual(transport.requests[0].request, { operation: 'getRun', id: value.run.id });
  assert.equal(transport.streams[0].request.afterSequence, 10);
  first(); first();
  assert.equal(transport.streams[0].signal.aborted, false);
  second();
  assert.equal(transport.streams[0].signal.aborted, true);
  assert.equal(store.state.connection, 'idle');
  assert.equal(store.state.stale, true);
});

test('Unicode deltas preserve source facts, deduplicate replay and never mutate past snapshots', async (t) => {
  const { store, transport, value } = setup(t);
  store.subscribe(() => {});
  await until(() => transport.streams.length === 1);
  const before = store.state;
  const event = delta(value);
  transport.emit(event);
  const after = store.state;
  assert.equal(after.snapshot.messages.items[0].content, 'A\u{1f600}\u4e2d');
  assert.equal(after.snapshot.messages.items[0].content_offset, 3);
  assert.equal(after.snapshot.run.last_event_seq, 11);
  assert.equal(before.snapshot.messages.items[0].content, 'A');
  assert.throws(() => { after.snapshot.messages.items[0].content = 'corrupt'; }, TypeError);
  transport.emit(event);
  assert.equal(store.state, after);
  assert.equal(transport.requests.length, 1);
});

test('a new mount discards late snapshot and stream delivery from the old subscription', async (t) => {
  const { store, transport, value } = setup(t);
  const pending = deferred();
  transport.response = () => pending.promise;
  const unsubscribe = store.subscribe(() => {});
  await until(() => transport.requests.length === 1);
  unsubscribe();
  transport.response = snapshot(20);
  store.subscribe(() => {});
  pending.resolve(value);
  await until(() => transport.streams.length === 1);
  assert.equal(store.state.snapshot.run.last_event_seq, 20);
  assert.equal(transport.requests.length, 2);
  assert.equal(transport.requests[0].signal.aborted, true);
  const detach = store.subscribe(() => {});
  detach();
  store.refresh();
  await until(() => transport.streams.length === 2);
  transport.emit(delta(value), 0);
  assert.equal(store.state.snapshot.run.last_event_seq, 20);
});

test('refresh cancels an outstanding snapshot and does not replay any command', async (t) => {
  const { store, transport } = setup(t);
  const pending = deferred();
  transport.response = () => pending.promise;
  store.subscribe(() => {});
  await until(() => transport.requests.length === 1);
  store.refresh();
  transport.response = snapshot(30);
  pending.resolve(snapshot(10));
  await until(() => transport.streams.length === 1);
  assert.equal(store.state.snapshot.run.last_event_seq, 30);
  assert.ok(transport.requests.every(({ request }) => request.operation === 'getRun'));
});

test('a sequence gap refreshes from the event floor and never applies missing text', async (t) => {
  const { store, transport, value } = setup(t);
  store.subscribe(() => {});
  await until(() => transport.streams.length === 1);
  transport.response = snapshot(12);
  transport.emit(delta(value, 'x', { seq: 12 }));
  assert.equal(store.state.stale, true);
  assert.equal(store.state.snapshot.messages.items[0].content, 'A');
  await until(() => transport.streams.length === 2);
  assert.equal(transport.streams[1].request.afterSequence, 12);
});

test('a snapshot behind an observed control event cannot enable stale controls', async (t) => {
  const { store, transport, value } = setup(t);
  store.subscribe(() => {});
  await until(() => transport.streams.length === 1);
  transport.emit(delta(value, 'x', { seq: 12 }));
  await until(() => store.state.connection === 'blocked');
  assert.equal(store.state.snapshot.run.last_event_seq, 10);
  assert.equal(store.state.stale, true);
  assert.equal(transport.streams.length, 1);
});

for (const kind of ['source', 'missing', 'content_ref', 'run_version', 'offset']) {
  test(`delta ${kind} mismatch reloads the authoritative snapshot`, async (t) => {
    const value = snapshot();
    const event = delta(value);
    if (kind === 'source') event.payload.source_attempt_id = 'another_attempt';
    if (kind === 'missing') event.payload.message_id = 'another_message';
    if (kind === 'content_ref') {
      delete value.messages.items[0].content;
      Object.assign(value.messages.items[0], { content_ref: 'projection_demo', content_hash: 'a'.repeat(64) });
    }
    if (kind === 'run_version') event.run_version += 1;
    if (kind === 'offset') { event.payload.start_offset += 1; event.payload.end_offset += 1; }
    const { store, transport } = setup(t, value);
    store.subscribe(() => {});
    await until(() => transport.streams.length === 1);
    const replacement = snapshot(11);
    replacement.run.version = event.run_version;
    transport.response = replacement;
    transport.emit(event);
    await until(() => transport.streams.length === 2);
    assert.equal(store.state.snapshot.messages.items[0].content, 'A');
    assert.equal(store.state.snapshot.run.last_event_seq, 11);
  });
}

test('every non-text event refreshes an atomic snapshot instead of assembling partial business facts', async (t) => {
  const { store, transport, value } = setup(t);
  store.subscribe(() => {});
  await until(() => transport.streams.length === 1);
  let sequence = value.run.last_event_seq;
  for (const [name, example] of Object.entries(fixtures.events)) {
    if (name === 'message.delta') continue;
    const event = { ...clone(example), run_id: value.run.id, seq: ++sequence, run_version: value.run.version };
    const count = transport.streams.length;
    transport.response = snapshot(sequence);
    transport.emit(event);
    await until(() => transport.streams.length === count + 1);
    assert.equal(store.state.snapshot.run.last_event_seq, sequence, name);
    assert.equal(store.state.snapshot.run.status, 'running', name);
  }
});

test('410 fetches a fresh snapshot before subscribing from the new cursor', async (t) => {
  const { store, transport } = setup(t);
  store.subscribe(() => {});
  await until(() => transport.streams.length === 1);
  transport.response = snapshot(40);
  transport.streams[0].fail(new BackendHttpError(410, {}));
  await until(() => transport.streams.length === 2);
  assert.equal(transport.requests.length, 2);
  assert.equal(transport.streams[1].request.afterSequence, 40);
});

test('EOF retains lifecycle facts, retries with a bound and requires explicit retry after exhaustion', async (t) => {
  const { store, transport } = setup(t);
  store.subscribe(() => {});
  for (let index = 0; index < options.maxFailures; index += 1) {
    await until(() => transport.streams.length === index + 1);
    transport.streams[index].end();
  }
  await until(() => store.state.connection === 'blocked');
  assert.equal(store.state.snapshot.run.status, 'running');
  assert.equal(store.state.error, 'BACKEND_STREAM_ENDED');
  assert.equal(transport.requests.length, options.maxFailures);
  store.retry();
  await until(() => transport.streams.length === options.maxFailures + 1);
  assert.equal(store.state.stale, false);
});

test('unknown event schema refreshes once then remains blocked for capability review', async (t) => {
  const { store, transport, value } = setup(t);
  store.subscribe(() => {});
  await until(() => transport.streams.length === 1);
  transport.emit({ ...delta(value), type: 'future.event' });
  await until(() => store.state.connection === 'blocked');
  assert.equal(transport.requests.length, 2);
  assert.equal(transport.streams.length, 1);
  assert.equal(store.state.stale, true);
});

test('a transport protocol rejection also refreshes before capability review', async (t) => {
  const { store, transport } = setup(t);
  store.subscribe(() => {});
  await until(() => transport.streams.length === 1);
  transport.streams[0].fail(new BackendTransportError('BACKEND_INVALID_RESPONSE'));
  await until(() => store.state.connection === 'blocked');
  assert.equal(transport.requests.length, 2);
  assert.equal(transport.streams.length, 1);
});

test('foreign Run events never mutate the selected projection or resume silently', async (t) => {
  const { store, transport, value } = setup(t);
  store.subscribe(() => {});
  await until(() => transport.streams.length === 1);
  transport.emit({ ...delta(value), run_id: 'foreign' });
  await until(() => store.state.connection === 'blocked');
  assert.equal(store.state.snapshot.run.id, value.run.id);
  assert.equal(store.state.snapshot.messages.items[0].content, 'A');
  assert.equal(transport.requests.length, 2);
});

test('manual retry wakes a long reconnect delay immediately', async (t) => {
  const value = snapshot();
  const transport = new Transport(value);
  const store = new RunStore(selection(value), transport, { ...options, retryDelayMs: 30_000, maxRetryDelayMs: 30_000 });
  t.after(() => store.close());
  store.subscribe(() => {});
  await until(() => transport.streams.length === 1);
  transport.streams[0].end();
  await until(() => store.state.connection === 'reconnecting');
  store.retry();
  await until(() => transport.streams.length === 2);
  assert.equal(store.state.stale, false);
});

for (const key of ['runId', 'sessionId', 'workspaceId']) {
  test(`snapshot ${key} ownership mismatch is blocked without publication`, async (t) => {
    const value = snapshot();
    const transport = new Transport(value);
    const store = new RunStore({ ...selection(value), [key]: 'foreign' }, transport, options);
    t.after(() => store.close());
    store.subscribe(() => {});
    await until(() => store.state.connection === 'blocked');
    assert.equal(store.state.snapshot, null);
    assert.equal(transport.streams.length, 0);
  });
}

test('401 blocks automatic retry and never publishes server diagnostics', async (t) => {
  const { store, transport } = setup(t);
  transport.response = () => { throw new BackendHttpError(401, { secret: 'do-not-display' }); };
  store.subscribe(() => {});
  await until(() => store.state.connection === 'blocked');
  assert.equal(transport.requests.length, 1);
  assert.equal(store.state.error, 'BACKEND_HTTP_401');
  assert.ok(!JSON.stringify(store.state).includes('do-not-display'));
});

test('a terminal snapshot ends observation with formal result intact', async (t) => {
  const value = snapshot();
  const message = value.messages.items[0];
  Object.assign(value.run, { status: 'succeeded', result_message_id: message.id, finished_at: '2026-12-05T00:01:00Z' });
  Object.assign(message, { status: 'final', usage_class: 'run_result' });
  const { store, transport } = setup(t, value);
  store.subscribe(() => {});
  await until(() => store.state.snapshot !== null);
  assert.equal(store.state.connection, 'idle');
  assert.equal(store.state.stale, false);
  assert.equal(transport.streams.length, 0);
  assert.equal(store.state.snapshot.run.result_message_id, message.id);
});

test('observer exceptions are isolated; close aborts transfers and rejects future subscribers', async (t) => {
  const { store, transport } = setup(t);
  store.subscribe(() => {});
  store.subscribe((state) => { if (state.snapshot) throw new Error('consumer failed'); });
  await until(() => transport.streams.length === 1);
  await store.close();
  assert.equal(transport.streams[0].signal.aborted, true);
  assert.equal(store.state.connection, 'closed');
  assert.throws(() => store.subscribe(() => {}), /RUN_STORE_CLOSED/);
});

test('subscription capacity and configurable retry limits are bounded', async (t) => {
  const { store, transport, value } = setup(t);
  for (let i = 0; i < 32; i += 1) store.subscribe(() => {});
  assert.throws(() => store.subscribe(() => {}), /RUN_STORE_LISTENER_LIMIT/);
  for (const bad of [{ maxFailures: Infinity }, { refreshDelayMs: 0 }, { maxFailures: 21 }, { secret: 1 }]) {
    assert.throws(() => new RunStore(selection(value), transport, bad), RangeError);
  }
});

test('native HTTP/SSE transport integrates snapshot, Unicode text and subscription teardown', async (t) => {
  const value = snapshot();
  const event = delta(value);
  const token = 't'.repeat(40);
  const requests = [];
  let disconnected = false;
  const server = createServer((request, response) => {
    requests.push(request.url);
    assert.equal(request.headers.authorization, `Bearer ${token}`);
    if (request.url.endsWith('/events?after_seq=10')) {
      response.writeHead(200, { 'content-type': 'text/event-stream' });
      response.write(`id: ${event.run_id}:${event.seq}\nevent: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
      response.on('close', () => { disconnected = true; });
    } else {
      response.writeHead(200, { 'content-type': 'application/json' });
      response.end(JSON.stringify(value));
    }
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const transport = new BackendHttpTransport({ host: '127.0.0.1', port: server.address().port, token }, codec);
  const store = new RunStore(selection(value), transport, options);
  t.after(async () => { await store.close(); transport.disconnect(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); });
  store.subscribe(() => {});
  await until(() => store.state.snapshot?.run.last_event_seq === 11);
  assert.equal(store.state.connection, 'streaming');
  assert.equal(store.state.snapshot.messages.items[0].content, 'A\u{1f600}\u4e2d');
  assert.equal(requests.length, 2);
  await store.close();
  await until(() => disconnected);
});

test('stream open callback failures cancel the body without leaking transport details', async () => {
  let cancelled = false;
  const transport = new BackendHttpTransport({ host: '127.0.0.1', port: 1234, token: 't'.repeat(40) }, codec, {
    fetch: async () => new Response(new ReadableStream({ cancel() { cancelled = true; } }),
      { status: 200, headers: { 'content-type': 'text/event-stream' } }),
  });
  await assert.rejects(transport.streamEvents({ operation: 'streamRunEvents', id: 'run_demo', afterSequence: 0 }, () => {},
    { onOpen() { throw new Error('private diagnostic'); } }), { code: 'BACKEND_CONSUMER_FAILED' });
  assert.equal(cancelled, true);
  transport.disconnect();
});
