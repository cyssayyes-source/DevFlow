import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { getEventListeners } from 'node:events';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { test } from 'node:test';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';
import { BACKEND_ROUTES, BackendHttpError, BackendHttpTransport } from '../dist/electron/main/backend/httpTransport.js';
import { workbenchSourceHashes } from '../dist/electron/main/backend/workbenchContracts.generated.js';

const token = 'test-only-workbench-secret-0000000000000000';
const binding = { host: '127.0.0.1', port: 45123, token };
const codec = new FrozenV2BackendContractCodec();
const workspace = (id = 'workspace_demo') => ({ id, name: 'DevFlow', canonical_root: 'D:\\workspaces\\DevFlow', created_at: '2026-12-07T00:00:00Z' });
const page = () => ({ items: [workspace()], next_cursor: null });
const errorBody = () => ({ request_id: 'request_demo', error: { code: 'UNAUTHENTICATED', message: 'Authentication required', retryable: false, details: {} } });
const rawJson = (text, status = 200, headers = {}) => new Response(text, { status, headers: { 'Content-Type': 'application/json', ...headers } });
const json = (value, status = 200) => rawJson(JSON.stringify(value), status);
const transport = (fetch, limits = {}) => new BackendHttpTransport(binding, codec, { fetch, limits });

function pendingBody() {
  let controller;
  let cancellations = 0;
  const body = new ReadableStream({ start(value) { controller = value; }, cancel() { cancellations += 1; } });
  return { body, get controller() { return controller; }, get cancellations() { return cancellations; } };
}

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

test('workbench schema and semantics hashes match sources without extending frozen operations', async () => {
  assert.equal(Object.keys(BACKEND_ROUTES).length, 19);
  assert.equal(Object.hasOwn(BACKEND_ROUTES, 'listWorkspaces'), false);
  assert.deepEqual(Object.keys(workbenchSourceHashes).sort(), ['contracts/schemas/workbench-v1/workbench.schema.json', 'contracts/workbench_v1.py']);
  for (const [source, expected] of Object.entries(workbenchSourceHashes)) {
    const text = (await readFile(new URL(`../../${source}`, import.meta.url), 'utf8')).replaceAll('\r\n', '\n');
    assert.equal(createHash('sha256').update(text).digest('hex'), expected, source);
  }
});

test('workspace discovery uses the fixed authenticated route in actual loopback HTTP', async () => {
  const received = [];
  const server = createServer((request, response) => {
    received.push({ path: request.url, method: request.method, authorization: request.headers.authorization, accept: request.headers.accept });
    response.writeHead(200, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify(page()));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const client = new BackendHttpTransport({ ...binding, port: server.address().port }, codec);
  try {
    assert.deepEqual(await client.listWorkspaces({ cursor: 'next_page-123', limit: 1 }), page());
    assert.deepEqual(received, [{ path: '/workbench/v1/workspaces?cursor=next_page-123&limit=1', method: 'GET', authorization: `Bearer ${token}`, accept: 'application/json' }]);
  } finally {
    client.disconnect();
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
});

test('workspace cursor encoding cannot inject routes, authority or additional query fields', async () => {
  let seen;
  const client = transport(async (url, init) => { seen = { url, init }; return json(page()); });
  await client.listWorkspaces({ cursor: 'a&limit=100+#/\u4e2d', limit: 1 });
  assert.equal(seen.url, 'http://127.0.0.1:45123/workbench/v1/workspaces?cursor=a%26limit%3D100%2B%23%2F%E4%B8%AD&limit=1');
  assert.equal(seen.init.redirect, 'manual');
  assert.equal(seen.init.credentials, 'omit');
  assert.equal(seen.init.cache, 'no-store');
  assert.equal(seen.init.body, undefined);
  assert.equal(seen.init.headers['Idempotency-Key'], undefined);
});

test('invalid workbench query values and accessor authority never dispatch', async () => {
  let calls = 0;
  let getterCalls = 0;
  const client = transport(async () => { calls += 1; return json(page()); });
  const accessor = Object.defineProperty({}, 'limit', { enumerable: true, get() { getterCalls += 1; return 1; } });
  for (const query of [null, [], 'cursor', { cursor: '' }, { cursor: 'x'.repeat(2049) }, { cursor: '\ud800' },
    { limit: 0 }, { limit: 101 }, { limit: 1.5 }, { limit: true }, { limit: '1' }, { limit: NaN },
    { cursor: undefined }, { url: 'https://example.com' }, { headers: {} }, accessor, Object.create({ limit: 1 })]) {
    await assert.rejects(client.listWorkspaces(query), { code: 'BACKEND_INVALID_REQUEST' });
  }
  assert.equal(calls, 0);
  assert.equal(getterCalls, 0);
});

test('workspace pages require full schema, unique IDs and the requested page bound', async () => {
  const invalid = [null, {}, { items: [] }, { ...page(), secret: 'private' }, { ...page(), next_cursor: '' },
    { ...page(), items: [{ ...workspace(), name: '' }] }, { ...page(), items: [{ ...workspace(), created_at: 'invalid' }] },
    { ...page(), items: [{ ...workspace(), canonical_root: 'x'.repeat(4097) }] },
    { ...page(), items: [workspace(), workspace()] },
    { ...page(), items: Array.from({ length: 101 }, (_, index) => workspace(`workspace_${index}`)) }];
  for (const body of invalid) await assert.rejects(transport(async () => json(body)).listWorkspaces(), { code: 'BACKEND_INVALID_RESPONSE', status: 200 });
  const query = { limit: 1 };
  await assert.rejects(transport(async () => {
    query.limit = 100;
    return json({ items: [workspace('one'), workspace('two')], next_cursor: null });
  }).listWorkspaces(query), { code: 'BACKEND_INVALID_RESPONSE', status: 200 });
  assert.deepEqual(await transport(async () => json({ items: [], next_cursor: null })).listWorkspaces(), { items: [], next_cursor: null });
});

test('only exact 200 is accepted and only validated frozen errors reach callers', async () => {
  for (const status of [201, 202, 206, 299]) {
    await assert.rejects(transport(async () => json(page(), status)).listWorkspaces(), { code: 'BACKEND_INVALID_RESPONSE', status });
  }
  for (const status of [401, 409, 422, 503]) {
    const body = errorBody();
    await assert.rejects(transport(async () => json(body, status)).listWorkspaces(), (error) => {
      assert.ok(error instanceof BackendHttpError);
      assert.equal(error.status, status);
      assert.deepEqual(error.body, body);
      assert.equal(JSON.stringify(error).includes(token), false);
      return true;
    });
    await assert.rejects(transport(async () => json({ error: { code: 'UNAUTHENTICATED' } }, status)).listWorkspaces(),
      { code: 'BACKEND_INVALID_RESPONSE', status });
  }
});

test('strict JSON and UTF-8 decoding reject ambiguous workspace responses', async () => {
  const valid = JSON.stringify(page());
  for (const body of [
    '{"items":[],"items":[],"next_cursor":null}',
    valid.replace('"name":"DevFlow"', '"name":"other","name":"DevFlow"'),
    valid.replace('"name":"DevFlow"', '"name":"\\ud800"'),
    `${valid} null`, '{broken', new Uint8Array([0xff]), new Uint8Array([0xf0, 0x9f]),
  ]) await assert.rejects(transport(async () => rawJson(body)).listWorkspaces(), { code: 'BACKEND_INVALID_RESPONSE', status: 200 });
  await assert.rejects(transport(async () => rawJson(valid, 200, { 'Content-Type': 'text/html' })).listWorkspaces(),
    { code: 'BACKEND_INVALID_RESPONSE', status: 200 });
});

test('workbench redirects and mismatched final response URLs cancel unread bodies', async () => {
  for (const scenario of ['status', 'redirected', 'url']) {
    const pending = pendingBody();
    const response = new Response(pending.body, { status: scenario === 'status' ? 307 : 200 });
    if (scenario !== 'status') Object.defineProperty(response, scenario, { value: scenario === 'redirected' ? true : 'https://example.com/' });
    await assert.rejects(transport(async () => response).listWorkspaces(), {
      code: scenario === 'url' ? 'BACKEND_INVALID_RESPONSE' : 'BACKEND_REDIRECT_REJECTED',
    });
    assert.equal(pending.cancellations, 1);
    assert.equal(response.body.locked, false);
  }
});

test('workbench response limits include declared and streamed bytes', async () => {
  for (const headers of [{ 'Content-Length': '999' }, { 'Content-Length': 'x' }, {}]) {
    const pending = pendingBody();
    pending.controller.enqueue(new TextEncoder().encode(JSON.stringify(page())));
    const response = new Response(pending.body, { headers: { 'Content-Type': 'application/json', ...headers } });
    await assert.rejects(transport(async () => response, { maxResponseBytes: 32 }).listWorkspaces(), { code: 'BACKEND_LIMIT_EXCEEDED' });
    assert.equal(pending.cancellations, 1);
    assert.equal(response.body.locked, false);
  }
});

test('workbench abort releases its body, transfer capacity and external signal listeners', async () => {
  const pending = pendingBody();
  const started = deferred();
  const abort = new AbortController();
  let calls = 0;
  const response = new Response(pending.body, { headers: { 'Content-Type': 'application/json' } });
  const client = transport(async () => { calls += 1; started.resolve(); return calls === 1 ? response : json(page()); }, { maxConcurrentRequests: 1 });
  const work = client.listWorkspaces({}, { signal: abort.signal });
  await started.promise;
  abort.abort();
  await assert.rejects(work, { code: 'BACKEND_CANCELLED' });
  assert.equal(pending.cancellations, 1);
  assert.equal(response.body.locked, false);
  assert.equal(getEventListeners(abort.signal, 'abort').length, 0);
  assert.deepEqual(await client.listWorkspaces(), page());
  await assert.rejects(client.listWorkspaces({}, { signal: abort.signal }), { code: 'BACKEND_CANCELLED' });
  assert.equal(calls, 2);
});

test('workbench deadline stops stalled reads and releases transfer capacity', async () => {
  const pending = pendingBody();
  let calls = 0;
  const client = transport(async () => ++calls === 1 ? new Response(pending.body, { headers: { 'Content-Type': 'application/json' } }) : json(page()),
    { requestTimeoutMs: 15, maxConcurrentRequests: 1 });
  await assert.rejects(client.listWorkspaces(), { code: 'BACKEND_TIMEOUT' });
  assert.equal(pending.cancellations, 1);
  assert.deepEqual(await client.listWorkspaces(), page());
});

test('workbench shares the frozen transport concurrency and disconnect boundary', async () => {
  const pending = [pendingBody(), pendingBody()];
  const started = deferred();
  let calls = 0;
  const client = transport(async () => {
    const response = new Response(pending[calls++].body, { headers: { 'Content-Type': 'application/json' } });
    if (calls === 2) started.resolve();
    return response;
  }, { maxConcurrentRequests: 2 });
  const first = client.listWorkspaces();
  const second = client.request({ operation: 'listSessions' });
  await started.promise;
  await assert.rejects(client.listWorkspaces(), { code: 'BACKEND_BUSY' });
  await assert.rejects(client.request({ operation: 'listSessions' }), { code: 'BACKEND_BUSY' });
  client.disconnect();
  await assert.rejects(first, { code: 'BACKEND_DISCONNECTED' });
  await assert.rejects(second, { code: 'BACKEND_DISCONNECTED' });
  await assert.rejects(client.listWorkspaces(), { code: 'BACKEND_DISCONNECTED' });
  assert.equal(calls, 2);
  assert.deepEqual(pending.map((item) => item.cancellations), [1, 1]);
});

test('workbench network failures are bounded stable errors with no implicit replay', async () => {
  let calls = 0;
  await assert.rejects(transport(async () => { calls += 1; throw new Error(token); }).listWorkspaces(),
    (error) => error.code === 'BACKEND_NETWORK_ERROR' && !JSON.stringify(error).includes(token));
  assert.equal(calls, 1);
});
