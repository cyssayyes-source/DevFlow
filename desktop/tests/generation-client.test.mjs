import assert from 'node:assert/strict';
import { getEventListeners } from 'node:events';
import { createServer } from 'node:http';
import { inspect } from 'node:util';
import { test } from 'node:test';
import { DesktopGenerationClient, GenerationHttpError } from '../dist/electron/main/backend/generationClient.js';
import { DesktopLifecycleClient } from '../dist/electron/main/backend/lifecycleClient.js';
import { DesktopLifecycleCodec } from '../dist/electron/main/backend/lifecycleCodec.js';
import { OwnerHandshakeCodec } from '../dist/electron/main/backend/ownerHandshakeCodec.js';
import { documents, intent, prepareRequest, prepared, run, status } from './generation-fixtures.mjs';

const token = 'ab'.repeat(32);
const marker = 'Fake_Generation_Transport_Secret!';
const binding = { host: '127.0.0.1', port: 45123, token };
const versions = { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 };
const listening = (changes = {}) => ({ protocol_version: 1, launch_id: 'launch_one', instance_id: 'desktop_instance',
  host: binding.host, port: binding.port, phase: 'listening', versions: { ...versions },
  capabilities: ['desktop-generation.v1'], compatible: true, proof: 'c'.repeat(64), ...changes });
const raw = (body, code = 200, headers = {}) => new Response(body, { status: code,
  headers: { 'content-type': 'application/json', 'cache-control': 'no-store', ...headers } });
const json = (body, code = 200, headers = {}) => raw(JSON.stringify(body), code, headers);
const client = (fetch, options = {}) => new DesktopGenerationClient(binding, listening(), { fetch, ...options });
const confirmed = (changes = {}) => ({ ...status(), state: 'consumed', confirmable: false, run: run(),
  credential_state: 'installed', authorization: 'active', confirmation_id: 'confirmation_one',
  worker_state: 'finished', execution: 'started', ...changes });
const confirmRequest = () => ({ ...documents().ConfirmRequest, secret: marker });
const resolveRequest = () => documents().ResolveRequest;

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

function stream() {
  let controller;
  let cancellations = 0;
  const body = new ReadableStream({ start(value) { controller = value; }, cancel() { cancellations += 1; } });
  return { body, get controller() { return controller; }, get cancellations() { return cancellations; } };
}

test('only the exact generation capability and compatible original lifecycle instantiate the cached client', () => {
  for (const capabilities of [[], ['run.observe'], ['run.control', 'workbench.create'], ['desktop-generation.v2']]) {
    const lifecycle = new DesktopLifecycleClient(binding, listening({ capabilities }), new DesktopLifecycleCodec());
    assert.throws(() => lifecycle.createGenerationClient(), { code: 'GENERATION_CAPABILITY_UNAVAILABLE' });
    lifecycle.close();
  }
  for (const name of Object.keys(versions)) {
    assert.throws(() => new DesktopGenerationClient(binding, listening({ versions: { ...versions, [name]: 9 } })),
      { code: 'GENERATION_PROTOCOL_INCOMPATIBLE' });
  }
  assert.throws(() => new DesktopGenerationClient(binding, listening({ compatible: false })), { code: 'GENERATION_PROTOCOL_INCOMPATIBLE' });
  for (const changed of [{ host: 'localhost' }, { port: 1 }, { token: 'private' }, { injected: true }]) {
    assert.throws(() => new DesktopGenerationClient({ ...binding, ...changed }, listening()), { code: 'GENERATION_BINDING_INVALID' });
  }
  const ownerListening = listening({ protocol_version: 2, capabilities: ['desktop.owner_watch', 'desktop-generation.v1'],
    owner_watch: { transport: 'inherited_pipe', descriptor: 3, verified: true } });
  const lifecycle = new DesktopLifecycleClient(binding, ownerListening, new OwnerHandshakeCodec());
  const first = lifecycle.createGenerationClient();
  assert.equal(first.instanceId, ownerListening.instance_id);
  assert.equal(first, lifecycle.createGenerationClient());
  assert.ok(!inspect(first).includes(token));
  lifecycle.retire();
  assert.throws(() => lifecycle.createGenerationClient(), { code: 'LIFECYCLE_CLOSED' });
});

test('all four fixed generation POSTs use actual authenticated loopback HTTP and retain the historical receipt', async () => {
  const seen = [];
  const server = createServer(async (request, response) => {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks));
    seen.push({ path: request.url, method: request.method, authorization: request.headers.authorization, body });
    const result = request.url.endsWith('/prepare') ? prepared() : request.url.endsWith('/revoke')
      ? confirmed({ authorization: 'revoked', credential_state: 'blocked' }) : confirmed();
    response.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
    response.end(JSON.stringify(result));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  const value = new DesktopGenerationClient({ ...binding, port }, listening({ port }));
  try {
    assert.deepEqual(await value.prepare(prepareRequest()), prepared());
    assert.deepEqual(await value.confirm(confirmRequest()), confirmed());
    assert.deepEqual(await value.resolve(resolveRequest()), confirmed());
    const revoke = { ...documents().RevokeRequest, expected_run_version: 9 };
    const receipt = await value.revoke(revoke);
    assert.deepEqual(receipt.run, run());
    assert.equal(receipt.run.version, 1);
    assert.deepEqual(seen.map((item) => item.path), ['prepare', 'confirm', 'resolve', 'revoke'].map((operation) => `/desktop-generation/v1/${operation}`));
    assert.ok(seen.every((item) => item.method === 'POST' && item.authorization === `Bearer ${token}`));
    assert.deepEqual(seen.map((item) => item.body), [prepareRequest(), confirmRequest(), resolveRequest(), revoke]);
    assert.ok(!inspect(value).includes(marker));
  } finally {
    value.close();
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
});

test('local shape, outer instance, byte bounds and accessor rejection precede dispatch', async () => {
  let calls = 0;
  let getters = 0;
  const value = client(async () => { calls += 1; return json(confirmed()); });
  const accessor = Object.defineProperty({}, 'instance_id', { enumerable: true, get() { getters += 1; return 'desktop_instance'; } });
  for (const request of [null, {}, accessor, { ...prepareRequest(), secret: marker },
    { ...prepareRequest(), request: { ...prepareRequest().request, text: 'x'.repeat(16_384) } }]) {
    await assert.rejects(value.prepare(request), { code: 'GENERATION_INVALID_DOCUMENT' });
  }
  await assert.rejects(value.prepare({ ...prepareRequest(), instance_id: 'foreign' }), { code: 'GENERATION_INSTANCE_CHANGED' });
  await assert.rejects(value.confirm({ ...confirmRequest(), secret: '\n' }), { code: 'GENERATION_INVALID_DOCUMENT' });
  assert.equal(calls, 0);
  assert.equal(getters, 0);
  assert.deepEqual(await value.confirm(confirmRequest()), confirmed());
});

test('prepare preserves exact original request/key/session/scope against mismatched replies and caller mutation', async () => {
  for (const mutate of [
    (body) => { body.instance_id = 'foreign'; body.status.instance_id = 'foreign'; },
    (body) => { body.session_id = 'foreign'; }, (body) => { body.idempotency_key = 'foreign'; },
    (body) => { body.intent.confirmation_scope = 'foreign'; body.status.intent.confirmation_scope = 'foreign'; },
    (body) => { body.request.text = 'different request'; },
  ]) {
    const result = prepared();
    mutate(result);
    await assert.rejects(client(async () => json(result)).prepare(prepareRequest()), { code: 'GENERATION_EVIDENCE_MISMATCH' });
  }
  const original = prepareRequest();
  const value = client(async () => { original.request.text = 'mutated after dispatch'; return json(prepared()); });
  assert.deepEqual(await value.prepare(original), prepared());
});

test('confirm/resolve/revoke require exact current instance and original intent; confirm also binds its own confirmation', async () => {
  for (const operation of ['confirm', 'resolve', 'revoke']) {
    for (const field of ['instance_id', 'intent_id', 'confirmation_scope', 'sha256']) {
      const result = confirmed();
      result.intent[field] = field === 'sha256' ? 'f'.repeat(64) : 'foreign';
      const request = operation === 'confirm' ? confirmRequest() : operation === 'resolve' ? resolveRequest() : documents().RevokeRequest;
      await assert.rejects(client(async () => json(result))[operation](request), { code: 'GENERATION_EVIDENCE_MISMATCH' });
    }
  }
  await assert.rejects(client(async () => json(confirmed({ confirmation_id: 'another' }))).confirm(confirmRequest()),
    { code: 'GENERATION_EVIDENCE_MISMATCH' });
  await assert.rejects(client(async () => json(confirmed({ instance_id: 'another' }))).resolve(resolveRequest()),
    { code: 'GENERATION_EVIDENCE_MISMATCH' });
});

test('timeout/rejection never permits another secret upload, even after resolve says confirmable', async () => {
  let calls = 0;
  const value = client(async (url) => {
    calls += 1;
    if (url.endsWith('/confirm')) throw new Error(marker);
    return json(status());
  });
  await assert.rejects(value.confirm(confirmRequest()), { code: 'GENERATION_NETWORK_ERROR' });
  assert.deepEqual(await value.resolve(resolveRequest()), status());
  for (const request of [confirmRequest(), { ...confirmRequest(), confirmation_id: 'replacement' },
    { ...confirmRequest(), intent: { ...intent(), sha256: 'f'.repeat(64) } }]) {
    await assert.rejects(value.confirm(request), { code: 'GENERATION_CONFIRM_ALREADY_ATTEMPTED' });
  }
  assert.equal(calls, 2);
  for (const code of [409, 422, 503]) {
    const failure = code === 409 ? 'GENERATION_ALREADY_RECEIVED' : code === 422 ? 'INVALID_REQUEST' : 'SERVICE_UNAVAILABLE';
    let count = 0;
    const rejected = client(async () => { count += 1; return json({ error_code: failure }, code); });
    await assert.rejects(rejected.confirm(confirmRequest()), { code: failure, status: code });
    await assert.rejects(rejected.confirm(confirmRequest()), { code: 'GENERATION_CONFIRM_ALREADY_ATTEMPTED' });
    assert.equal(count, 1);
  }
});

test('simultaneous confirmations cannot dispatch twice and local cancellation before dispatch consumes no attempt', async () => {
  const pending = deferred();
  let calls = 0;
  const value = client(async () => { calls += 1; return pending.promise; });
  const aborted = new AbortController();
  aborted.abort();
  await assert.rejects(value.confirm(confirmRequest(), aborted.signal), { code: 'GENERATION_CANCELLED' });
  const first = value.confirm(confirmRequest());
  await assert.rejects(value.confirm(confirmRequest()), { code: 'GENERATION_CONFIRM_ALREADY_ATTEMPTED' });
  pending.resolve(json(confirmed()));
  assert.deepEqual(await first, confirmed());
  assert.equal(calls, 1);
});

test('request concurrency refuses before consuming a confirm attempt and recovers after cancellation', async () => {
  let calls = 0;
  const pending = Array.from({ length: 4 }, () => deferred());
  const value = client(async () => calls < 4 ? pending[calls++].promise : (calls++, json(confirmed())));
  const controllers = Array.from({ length: 4 }, () => new AbortController());
  const requests = controllers.map((controller) => value.resolve(resolveRequest(), controller.signal));
  const completed = Promise.all(requests.map((request) => assert.rejects(request, { code: 'GENERATION_CANCELLED' })));
  await assert.rejects(value.confirm(confirmRequest()), { code: 'GENERATION_BUSY' });
  controllers.forEach((controller) => controller.abort());
  await completed;
  assert.deepEqual(await value.confirm(confirmRequest()), confirmed());
  assert.equal(calls, 5);
  pending.forEach((item) => item.resolve(json(status())));
});

test('bounded confirmation attempt history cannot evict an old attempt to permit another upload', async () => {
  let calls = 0;
  const value = client(async (_url, options) => {
    calls += 1;
    const request = JSON.parse(Buffer.from(options.body));
    return json(confirmed({ intent: request.intent }));
  });
  for (let index = 0; index < 1024; index += 1) {
    await value.confirm({ ...confirmRequest(), intent: { ...intent(), intent_id: `intent_${index}` } });
  }
  await assert.rejects(value.confirm({ ...confirmRequest(), intent: { ...intent(), intent_id: 'intent_0' } }),
    { code: 'GENERATION_CONFIRM_ALREADY_ATTEMPTED' });
  await assert.rejects(value.confirm({ ...confirmRequest(), intent: { ...intent(), intent_id: 'intent_extra' } }),
    { code: 'GENERATION_ATTEMPT_CAPACITY' });
  assert.equal(calls, 1024);
});

test('only the two strict fixed error envelopes expose sanitized status and code', async () => {
  for (const [code, body] of [[409, { error_code: 'RUN_VERSION_CONFLICT' }], [429, { error_code: 'GENERATION_CAPACITY' }],
    [401, { protocol_version: 1, error_code: 'AUTHENTICATION_REQUIRED' }], [413, { protocol_version: 1, error_code: 'PAYLOAD_TOO_LARGE' }]]) {
    await assert.rejects(client(async () => json(body, code)).resolve(resolveRequest()), (error) => {
      assert.ok(error instanceof GenerationHttpError);
      assert.equal(error.status, code);
      assert.equal(error.code, body.error_code);
      assert.equal(error.cause, undefined);
      assert.equal(error.body, undefined);
      return true;
    });
  }
  for (const [code, body] of [[409, { error_code: marker }], [409, { error_code: 'UNKNOWN_CODE' }],
    [409, { error_code: 'INVALID_REQUEST' }], [500, { protocol_version: 2, error_code: 'INTERNAL_ERROR' }],
    [503, { error_code: 'SERVICE_UNAVAILABLE', secret: marker }]]) {
    await assert.rejects(client(async () => json(body, code)).resolve(resolveRequest()), (error) => {
      assert.equal(error.code, 'GENERATION_INVALID_RESPONSE');
      assert.ok(!inspect(error).includes(marker));
      assert.ok(!JSON.stringify(error).includes(token));
      return true;
    });
  }
});

test('redirects, undeclared success, wrong URL or response metadata are refused and unread bodies cancelled', async () => {
  for (const scenario of ['redirect', 'redirected', 'url', 'status', 'type', 'cache']) {
    const source = stream();
    const response = raw(source.body, scenario === 'redirect' ? 307 : scenario === 'status' ? 201 : 200,
      scenario === 'type' ? { 'content-type': 'text/html' } : scenario === 'cache' ? { 'cache-control': 'public' } : {});
    if (scenario === 'redirected') Object.defineProperty(response, 'redirected', { value: true });
    if (scenario === 'url') Object.defineProperty(response, 'url', { value: 'https://untrusted.example/' });
    await assert.rejects(client(async () => response).resolve(resolveRequest()), {
      code: ['redirect', 'redirected', 'url'].includes(scenario) ? 'GENERATION_REDIRECT_REJECTED' : 'GENERATION_INVALID_RESPONSE',
    });
    assert.equal(source.cancellations, 1);
    assert.equal(response.body.locked, false);
  }
});

test('response size is bounded by declared and actual bytes; wrong content length and ambiguous JSON reject', async () => {
  for (const length of ['262145', 'invalid', '-1', '9007199254740992']) {
    const source = stream();
    await assert.rejects(client(async () => raw(source.body, 200, { 'content-length': length })).resolve(resolveRequest()),
      { code: 'GENERATION_LIMIT_EXCEEDED' });
    assert.equal(source.cancellations, 1);
  }
  await assert.rejects(client(async () => raw(' '.repeat(262145))).resolve(resolveRequest()), { code: 'GENERATION_LIMIT_EXCEEDED' });
  await assert.rejects(client(async () => json(status(), 200, { 'content-length': '1' })).resolve(resolveRequest()),
    { code: 'GENERATION_INVALID_RESPONSE' });
  const valid = JSON.stringify(status());
  for (const body of [new Uint8Array([0xff]), '\ufeff' + valid,
    valid.replace('"observation_id":1', '"observation_id":1.0'), valid.replace('"expired":false', '"expired":true,"expired":false'),
    valid + ' null', valid.replace('"state":"prepared"', '"state":"\\ud800"')]) {
    await assert.rejects(client(async () => raw(body)).resolve(resolveRequest()), { code: 'GENERATION_INVALID_RESPONSE' });
  }
});

test('lifecycle retirement cancels pending generation reads, removes listeners and never issues backend cancellation', async () => {
  const source = stream();
  let calls = 0;
  const lifecycle = new DesktopLifecycleClient(binding, listening(), new DesktopLifecycleCodec(), {
    fetch: async () => { calls += 1; return raw(source.body); },
  });
  const value = lifecycle.createGenerationClient();
  const external = new AbortController();
  const result = value.resolve(resolveRequest(), external.signal);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(getEventListeners(external.signal, 'abort').length, 1);
  lifecycle.retire();
  await assert.rejects(result, { code: 'GENERATION_CLOSED' });
  assert.equal(getEventListeners(external.signal, 'abort').length, 0);
  assert.equal(source.cancellations, 1);
  assert.equal(source.body.locked, false);
  await assert.rejects(value.resolve(resolveRequest()), { code: 'GENERATION_CLOSED' });
  assert.equal(calls, 1);
});

test('header and body deadlines remain bounded, including a late response from an aborted fetch', async () => {
  const pending = deferred();
  const value = client(async () => pending.promise, { requestTimeoutMs: 10 });
  await assert.rejects(value.confirm(confirmRequest()), { code: 'GENERATION_TIMEOUT' });
  await assert.rejects(value.confirm(confirmRequest()), { code: 'GENERATION_CONFIRM_ALREADY_ATTEMPTED' });
  const late = stream();
  pending.resolve(raw(late.body));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(late.cancellations, 1);
  const source = stream();
  await assert.rejects(client(async () => raw(source.body), { requestTimeoutMs: 10 }).resolve(resolveRequest()),
    { code: 'GENERATION_TIMEOUT' });
  assert.equal(source.cancellations, 1);
  assert.equal(source.body.locked, false);
});

test('fixed request options exclude cookies, redirects, generic command keys and retries', async () => {
  let seen;
  const value = client(async (url, init) => { seen = { url, init }; return json(prepared()); });
  await value.prepare(prepareRequest());
  assert.equal(seen.url, 'http://127.0.0.1:45123/desktop-generation/v1/prepare');
  assert.deepEqual(Object.keys(seen.init.headers).sort(), ['Accept', 'Authorization', 'Content-Type']);
  assert.equal(seen.init.redirect, 'manual');
  assert.equal(seen.init.credentials, 'omit');
  assert.equal(seen.init.cache, 'no-store');
  assert.equal(seen.init.method, 'POST');
});
