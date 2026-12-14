import assert from 'node:assert/strict';
import { getEventListeners } from 'node:events';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { test } from 'node:test';
import {
  BACKEND_ROUTES, BackendHttpError, BackendHttpTransport, BackendTransportError,
} from '../dist/electron/main/backend/httpTransport.js';

const token = 'test-only-startup-secret-0000000000000000';
const binding = () => ({ host: '127.0.0.1', port: 45123, token });
const bytes = (text) => new TextEncoder().encode(text);
const json = (value, status = 200) => new Response(JSON.stringify(value), {
  status, headers: { 'Content-Type': 'application/json; charset=utf-8' },
});
const event = (seq, overrides = {}) => ({ run_id: 'run_1', schema_version: 2, type: 'message.delta', seq, ...overrides });
const frame = (payload) => `id: ${payload.run_id}:${payload.seq}\nevent: ${payload.type}\ndata: ${JSON.stringify(payload)}\n\n`;
const streamRequest = (overrides = {}) => ({ operation: 'streamRunEvents', id: 'run_1', afterSequence: 5, ...overrides });

// Explicit test-only codec. Production must inject full schema/semantic validation.
const codec = (overrides = {}) => ({
  decodeJson: JSON.parse,
  validateRequest() {},
  validateResponse(_operation, _status, body) { assert.equal(typeof body, 'object'); },
  validateEvent(envelope, body) {
    assert.equal(envelope.id, `${body.run_id}:${body.seq}`);
    assert.equal(envelope.event, body.type);
    assert.equal(body.schema_version, 2);
  },
  ...overrides,
});

const transport = (fetch, options = {}, contract = codec()) => new BackendHttpTransport(binding(), contract, { fetch, ...options });

function pendingBody() {
  let controls;
  let cancellations = 0;
  const body = new ReadableStream({
    start(controller) { controls = controller; },
    cancel() { cancellations += 1; },
  });
  return { body, get controller() { return controls; }, get cancellations() { return cancellations; } };
}

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

test('fixed transport routes match every frozen v2 operation', async () => {
  const spec = JSON.parse(await readFile(new URL('../../contracts/openapi.v2.json', import.meta.url), 'utf8'));
  const expected = {};
  for (const [path, value] of Object.entries(spec.paths)) {
    for (const method of ['get', 'post']) {
      if (value[method]) expected[value[method].operationId] = { path, method: method.toUpperCase() };
    }
  }
  assert.deepEqual(Object.fromEntries(Object.entries(BACKEND_ROUTES).map(([key, { path, method }]) => [key, { path, method }])), expected);
  assert.equal(Object.keys(expected).length, 19);
  assert.throws(() => { BACKEND_ROUTES.getRun.path = '/other'; }, TypeError);
  assert.throws(() => BACKEND_ROUTES.getRun.query.push('url'), TypeError);
});

test('binding accepts only literal loopback, a valid port and a bounded bearer token', () => {
  for (const override of [
    { host: 'localhost' }, { host: '127.0.0.2' }, { host: 'example.com' }, { host: '127.1' },
    { port: 0 }, { port: 65536 }, { port: 80.5 }, { token: 'short' }, { token: `${token}\r\nOther: true` },
    { url: 'http://example.com' },
  ]) assert.throws(() => new BackendHttpTransport({ ...binding(), ...override }, codec()), TypeError);
  const ipv6 = new BackendHttpTransport({ ...binding(), host: '[::1]' }, codec());
  ipv6.disconnect();
  assert.throws(() => new BackendHttpTransport(binding(), undefined), TypeError);
  assert.throws(() => new BackendHttpTransport(binding(), { decodeJson: JSON.parse }), TypeError);
});

test('transport bounds configuration and keeps binding/token out of enumerable state', () => {
  for (const limits of [{ requestTimeoutMs: 0 }, { maxResponseBytes: Infinity }, { maxConcurrentRequests: 33 }, { unknown: 1 }]) {
    assert.throws(() => transport(async () => json({}), { limits }), RangeError);
  }
  const client = transport(async () => json({}));
  assert.equal(JSON.stringify(client), '{}');
});

test('main holds authentication and only constructs a fixed route with encoded query', async () => {
  let seen;
  const client = transport(async (url, init) => { seen = { url, init }; return json({ items: [] }); });
  const result = await client.request({ operation: 'listMessages', id: 'session_1', query: { cursor: 'a&b=+#\u4e2d', limit: 7 } });
  assert.equal(result.status, 200);
  assert.equal(seen.url, 'http://127.0.0.1:45123/api/v2/sessions/session_1/messages?cursor=a%26b%3D%2B%23%E4%B8%AD&limit=7');
  assert.equal(seen.init.headers.Authorization, `Bearer ${token}`);
  assert.equal(seen.init.redirect, 'manual');
  assert.equal(seen.init.credentials, 'omit');
  assert.equal(seen.init.cache, 'no-store');
  assert.equal(seen.init.method, 'GET');
});

test('command uses caller-owned idempotency key and pinned HITL header without retry', async () => {
  let calls = 0;
  const client = transport(async (_url, init) => {
    calls += 1;
    assert.equal(init.headers['Idempotency-Key'], 'request:123');
    assert.equal(init.headers['X-DevFlow-HITL-Version'], '1');
    assert.equal(init.headers['Content-Type'], 'application/json');
    assert.equal(init.body, '{"expected_pause_generation":3}');
    return json({ error: { code: 'PAUSE_GENERATION_CONFLICT' } }, 409);
  });
  await assert.rejects(client.request({ operation: 'continueRun', id: 'run_1', idempotencyKey: 'request:123', body: { expected_pause_generation: 3 } }),
    (error) => error instanceof BackendHttpError && error.status === 409 && error.body.error.code === 'PAUSE_GENERATION_CONFLICT');
  assert.equal(calls, 1);
});

test('invalid operation, path, parameter, body and authority fields never reach fetch', async () => {
  let calls = 0;
  const client = transport(async () => { calls += 1; return json({}); });
  const invalid = [
    { operation: 'unknown' }, { operation: 'toString' }, { operation: 'getRun', id: '../other' },
    { operation: 'getRun', id: 'run_1', url: 'http://example.com' },
    { operation: 'getHealth', headers: { Authorization: 'other' } }, { operation: 'getHealth', body: {} },
    { operation: 'getRun', id: 'run_1', query: { path: '/raw' } },
    { operation: 'getRun', id: 'run_1', query: { limit: 101 } },
    { operation: 'listSessions', query: { cursor: '' } }, { operation: 'listSessions', query: { limit: 1.5 } },
    { operation: 'createSession' }, { operation: 'cancelRun', id: 'run_1', body: {} },
    { operation: 'cancelRun', id: 'run_1', body: {}, idempotencyKey: 'a\nAuthorization:x' },
    { operation: 'streamRunEvents', id: 'run_1', afterSequence: 0 }, null,
  ];
  for (const request of invalid) await assert.rejects(client.request(request), { code: 'BACKEND_INVALID_REQUEST' });
  for (const override of [{ afterSequence: -1 }, { afterSequence: Number.MAX_SAFE_INTEGER + 1 }, { lastEventId: 'run_2:3' }, { operation: 'getRun' }]) {
    await assert.rejects(client.streamEvents(streamRequest(override), () => {}), { code: 'BACKEND_INVALID_REQUEST' });
  }
  assert.equal(calls, 0);
});

test('required contract request/response validation gates network and returned facts', async () => {
  let calls = 0;
  const fetch = async () => { calls += 1; return json({}); };
  const requestClient = transport(fetch, {}, codec({ validateRequest() { throw new Error('private diagnostic'); } }));
  await assert.rejects(requestClient.request({ operation: 'getHealth' }), { code: 'BACKEND_INVALID_REQUEST' });
  assert.equal(calls, 0);
  const responseClient = transport(fetch, {}, codec({ validateResponse() { throw new Error('private diagnostic'); } }));
  await assert.rejects(responseClient.request({ operation: 'getHealth' }), { code: 'BACKEND_INVALID_RESPONSE', status: 200 });
  assert.equal(calls, 1);
});

test('request byte limit counts UTF-8 and prevents dispatch', async () => {
  const client = transport(async () => assert.fail(), { limits: { maxRequestBytes: 10 } });
  await assert.rejects(client.request({ operation: 'createSession', body: { text: '\u4e2d\u6587' } }), { code: 'BACKEND_LIMIT_EXCEEDED' });
});

test('HTTP redirects are denied and response bodies are cancelled', async () => {
  const pending = pendingBody();
  const client = transport(async () => new Response(pending.body, { status: 307, headers: { Location: 'https://example.com/' } }));
  await assert.rejects(client.request({ operation: 'getHealth' }), { code: 'BACKEND_REDIRECT_REJECTED', status: 307 });
  assert.equal(pending.cancellations, 1);
});

test('redirected or mismatched final response URLs cannot be accepted', async () => {
  for (const properties of [{ redirected: true }, { url: 'http://127.0.0.1:45123/other' }]) {
    const response = json({});
    for (const [key, value] of Object.entries(properties)) Object.defineProperty(response, key, { value });
    await assert.rejects(transport(async () => response).request({ operation: 'getHealth' }), BackendTransportError);
    assert.equal(response.body.locked, false);
  }
});

test('content type, invalid JSON, invalid UTF-8 and truncated UTF-8 fail explicitly', async () => {
  for (const response of [
    new Response('{}', { headers: { 'Content-Type': 'text/html' } }),
    new Response('{broken', { headers: { 'Content-Type': 'application/json' } }),
    new Response(new Uint8Array([0xff]), { headers: { 'Content-Type': 'application/json' } }),
    new Response(new Uint8Array([0xf0, 0x9f]), { headers: { 'Content-Type': 'application/json' } }),
  ]) await assert.rejects(transport(async () => response).request({ operation: 'getHealth' }), { code: 'BACKEND_INVALID_RESPONSE' });
});

test('response size bounds apply to both declared and streamed bytes and release locks', async () => {
  for (const headers of [{ 'Content-Length': '999' }, {}, { 'Content-Length': 'x' }]) {
    const pending = pendingBody();
    pending.controller.enqueue(bytes('{"value":"too long"}'));
    const response = new Response(pending.body, { headers: { 'Content-Type': 'application/json', ...headers } });
    const client = transport(async () => response, { limits: { maxResponseBytes: 5 } });
    await assert.rejects(client.request({ operation: 'getHealth' }), { code: 'BACKEND_LIMIT_EXCEEDED' });
    assert.equal(pending.cancellations, 1);
    assert.equal(response.body.locked, false);
  }
});

test('HTTP errors preserve validated 410 cursor information without response headers or token', async () => {
  const body = { error: { code: 'EVENT_CURSOR_EXPIRED', details: { earliest_event_seq: 10 } } };
  const client = transport(async () => json(body, 410));
  await assert.rejects(client.streamEvents(streamRequest(), () => assert.fail()), (error) => {
    assert.ok(error instanceof BackendHttpError);
    assert.equal(error.status, 410);
    assert.deepEqual(error.body, body);
    assert.equal(JSON.stringify(error).includes(token), false);
    return true;
  });
});

test('caller abort cancels a stalled body and removes all external signal listeners', async () => {
  const controller = new AbortController();
  const pending = pendingBody();
  const response = new Response(pending.body, { headers: { 'Content-Type': 'application/json' } });
  const started = deferred();
  const client = transport(async () => { started.resolve(); return response; });
  const work = client.request({ operation: 'getHealth' }, { signal: controller.signal });
  await started.promise;
  controller.abort();
  await assert.rejects(work, { code: 'BACKEND_CANCELLED' });
  assert.equal(pending.cancellations, 1);
  assert.equal(getEventListeners(controller.signal, 'abort').length, 0);
  assert.equal(response.body.locked, false);
});

test('pre-aborted requests do not dispatch and normal completion removes listeners', async () => {
  const aborted = new AbortController();
  aborted.abort();
  await assert.rejects(transport(async () => assert.fail()).request({ operation: 'getHealth' }, { signal: aborted.signal }), { code: 'BACKEND_CANCELLED' });
  assert.equal(getEventListeners(aborted.signal, 'abort').length, 0);
  const active = new AbortController();
  await transport(async () => json({})).request({ operation: 'getHealth' }, { signal: active.signal });
  assert.equal(getEventListeners(active.signal, 'abort').length, 0);
});

test('request deadline aborts a stalled read and releases capacity', async () => {
  const pending = pendingBody();
  let calls = 0;
  const client = transport(async () => ++calls === 1 ? new Response(pending.body, { headers: { 'Content-Type': 'application/json' } }) : json({}),
    { limits: { requestTimeoutMs: 15, maxConcurrentRequests: 1 } });
  await assert.rejects(client.request({ operation: 'getHealth' }), { code: 'BACKEND_TIMEOUT' });
  assert.equal(pending.cancellations, 1);
  await client.request({ operation: 'getHealth' });
});

test('bounded concurrency and disconnect abort all active requests without admitting new ones', async () => {
  const pending = [pendingBody(), pendingBody()];
  const started = deferred();
  let calls = 0;
  const client = transport(async () => {
    const response = new Response(pending[calls++].body, { headers: { 'Content-Type': 'application/json' } });
    if (calls === 2) started.resolve();
    return response;
  }, { limits: { maxConcurrentRequests: 2 } });
  const first = client.request({ operation: 'getHealth' });
  const second = client.request({ operation: 'getHealth' });
  await started.promise;
  await assert.rejects(client.request({ operation: 'getHealth' }), { code: 'BACKEND_BUSY' });
  client.disconnect();
  await assert.rejects(first, { code: 'BACKEND_DISCONNECTED' });
  await assert.rejects(second, { code: 'BACKEND_DISCONNECTED' });
  await assert.rejects(client.request({ operation: 'getHealth' }), { code: 'BACKEND_DISCONNECTED' });
  assert.equal(calls, 2);
  assert.deepEqual(pending.map((entry) => entry.cancellations), [1, 1]);
});

test('SSE emits validated frames in order across arbitrary UTF-8 chunk boundaries', async () => {
  const data = bytes(`: heartbeat\n\n${frame(event(6, { text: '\u4e2d\u{1f680}' }))}${frame(event(7))}data: incomplete`);
  const body = new ReadableStream({ start(controller) { for (const byte of data) controller.enqueue(new Uint8Array([byte])); controller.close(); } });
  const received = [];
  const client = transport(async (url, init) => {
    assert.equal(url, 'http://127.0.0.1:45123/api/v2/runs/run_1/events?after_seq=5');
    assert.equal(init.headers.Accept, 'text/event-stream');
    assert.equal(init.headers['Last-Event-ID'], undefined);
    return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } });
  });
  await client.streamEvents(streamRequest(), (envelope, payload) => { received.push([envelope.id, payload.text]); });
  assert.deepEqual(received, [['run_1:6', '\u4e2d\u{1f680}'], ['run_1:7', undefined]]);
});

test('SSE slices large network chunks before decoding and bounds an oversized frame', async () => {
  const events = Array.from({ length: 700 }, (_, index) => frame(event(index + 6, { text: 'x'.repeat(100) }))).join('');
  let count = 0;
  await transport(async () => new Response(events, { headers: { 'Content-Type': 'text/event-stream' } })).streamEvents(streamRequest(), () => { count += 1; });
  assert.equal(count, 700);
  const pending = pendingBody();
  pending.controller.enqueue(bytes(`data: ${'x'.repeat(300 * 1024)}`));
  const response = new Response(pending.body, { headers: { 'Content-Type': 'text/event-stream' } });
  await assert.rejects(transport(async () => response).streamEvents(streamRequest(), () => assert.fail()), { code: 'BACKEND_LIMIT_EXCEEDED' });
  assert.equal(pending.cancellations, 1);
  assert.equal(response.body.locked, false);
});

test('invalid/foreign SSE events are never delivered and cancel the reader', async () => {
  for (const input of [frame(event(6, { run_id: 'run_other' })), frame(event(6, { schema_version: 3 })), 'id: run_1:6\nevent: message.delta\ndata: {broken\n\n']) {
    const pending = pendingBody();
    pending.controller.enqueue(bytes(input));
    const response = new Response(pending.body, { headers: { 'Content-Type': 'text/event-stream' } });
    await assert.rejects(transport(async () => response).streamEvents(streamRequest(), () => assert.fail()), { code: 'BACKEND_INVALID_RESPONSE' });
    assert.equal(pending.cancellations, 1);
    assert.equal(response.body.locked, false);
  }
});

test('SSE consumer failure stops delivery and releases the connection', async () => {
  const pending = pendingBody();
  pending.controller.enqueue(bytes(frame(event(6)) + frame(event(7))));
  let count = 0;
  await assert.rejects(transport(async () => new Response(pending.body, { headers: { 'Content-Type': 'text/event-stream' } }))
    .streamEvents(streamRequest(), () => { count += 1; throw new Error('private diagnostic'); }), { code: 'BACKEND_CONSUMER_FAILED' });
  assert.equal(count, 1);
  assert.equal(pending.cancellations, 1);
});

test('SSE idle timeout and unsubscribe release reader/signal listeners', async () => {
  for (const abort of [false, true]) {
    const pending = pendingBody();
    const controller = new AbortController();
    const connected = deferred();
    const response = new Response(pending.body, { headers: { 'Content-Type': 'text/event-stream' } });
    const client = transport(async () => { connected.resolve(); return response; }, { limits: { streamIdleTimeoutMs: 15 } });
    const task = client.streamEvents(streamRequest(), () => assert.fail(), { signal: controller.signal });
    await connected.promise;
    if (abort) controller.abort();
    await assert.rejects(task, { code: abort ? 'BACKEND_CANCELLED' : 'BACKEND_TIMEOUT' });
    assert.equal(pending.cancellations, 1);
    assert.equal(getEventListeners(controller.signal, 'abort').length, 0);
    assert.equal(response.body.locked, false);
  }
});

test('network failures expose stable codes without diagnostics or implicit retries', async () => {
  let calls = 0;
  await assert.rejects(transport(async () => { calls += 1; throw new Error(token); }).request({ operation: 'getHealth' }),
    (error) => error.code === 'BACKEND_NETWORK_ERROR' && !JSON.stringify(error).includes(token));
  assert.equal(calls, 1);
});

test('real loopback fetch carries authentication and never follows a redirect', async () => {
  const received = [];
  const server = createServer((request, response) => {
    received.push({ path: request.url, token: request.headers.authorization });
    if (request.url === '/api/v2/health') {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end('{"status":"healthy"}');
    } else {
      response.writeHead(302, { Location: '/credential-target' });
      response.end();
    }
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const client = new BackendHttpTransport({ ...binding(), port: server.address().port }, codec());
  try {
    assert.deepEqual(await client.request({ operation: 'getHealth' }), { status: 200, body: { status: 'healthy' } });
    await assert.rejects(client.request({ operation: 'getRun', id: 'run_1' }), { code: 'BACKEND_REDIRECT_REJECTED' });
    assert.deepEqual(received, [
      { path: '/api/v2/health', token: `Bearer ${token}` }, { path: '/api/v2/runs/run_1', token: `Bearer ${token}` },
    ]);
  } finally {
    client.disconnect();
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
});

test('Skill source management uses fixed authenticated routes and validates path-free responses', async () => {
  const received = [];
  const source = { source_id: 'user-skills', scope: 'user', workspace_id: null,
    root_name: 'skills', enabled: true, config_version: 1 };
  const rootPath = 'C:\\Users\\test\\skills';
  const server = createServer(async (request, response) => {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    received.push({ path: request.url, method: request.method, token: request.headers.authorization,
      body: Buffer.concat(chunks).toString('utf8') });
    response.writeHead(200, { 'Content-Type': 'application/json' });
    response.end(request.method === 'GET' ? JSON.stringify({ sources: [source] }) : JSON.stringify({ source }));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const client = new BackendHttpTransport({ ...binding(), port: server.address().port }, codec());
  try {
    const registered = await client.manageSkillSources({ operation: 'registerSkillSource', source_id: 'user-skills',
      scope: 'user', workspace_id: null, root_path: rootPath, expected_version: null });
    assert.deepEqual(registered, { source });
    const listed = await client.manageSkillSources({ operation: 'listSkillSources', workspace_id: 'workspace_1' });
    assert.deepEqual(listed, { sources: [source] });
    const userOnly = await client.manageSkillSources({ operation: 'listSkillSources', workspace_id: null,
      include_disabled: true });
    assert.deepEqual(userOnly, { sources: [source] });
    assert.deepEqual(received, [
      { path: '/api/v2/skills/sources/register', method: 'POST', token: 'Bearer ' + token,
        body: JSON.stringify({ source_id: 'user-skills', scope: 'user', workspace_id: null,
          root_path: rootPath, expected_version: null }) },
      { path: '/api/v2/skills/sources?workspace_id=workspace_1', method: 'GET', token: 'Bearer ' + token, body: '' },
      { path: '/api/v2/skills/sources?include_disabled=1', method: 'GET', token: 'Bearer ' + token, body: '' },
    ]);
    assert.equal(JSON.stringify(registered).includes(rootPath), false);
  } finally {
    client.disconnect();
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
});
