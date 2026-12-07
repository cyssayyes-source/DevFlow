import assert from 'node:assert/strict';
import { getEventListeners } from 'node:events';
import { createServer } from 'node:http';
import { inspect } from 'node:util';
import { test } from 'node:test';
import { DesktopProfileClient, ProfileHttpError } from '../dist/electron/main/backend/profileClient.js';
import { documents, envelope, proposal, receipt, record } from './profile-fixtures.mjs';

const token = 'ac'.repeat(32);
const binding = { host: '127.0.0.1', port: 45123, token };
const versions = { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 };
const listening = (changes = {}) => ({ protocol_version: 1, launch_id: 'launch_one', instance_id: 'desktop_instance',
  host: binding.host, port: binding.port, phase: 'listening', versions: { ...versions },
  capabilities: ['desktop-profiles.v1'], compatible: true, proof: 'c'.repeat(64), ...changes });
const raw = (body, code = 200, headers = {}) => new Response(body, { status: code,
  headers: { 'content-type': 'application/json', 'cache-control': 'no-store', ...headers } });
const json = (body, code = 200, headers = {}) => raw(JSON.stringify(body), code, headers);
const client = (fetch, options = {}) => new DesktopProfileClient(binding, listening(), { fetch, ...options });
const registerRequest = () => documents().RegisterRequest;
const revokeRequest = () => documents().RevokeRequest;
const getRequest = () => documents().GetRequest;
const listRequest = () => documents().ListRequest;
const historyRequest = () => documents().HistoryRequest;
const registration = (options = {}) => {
  const value = record(options);
  return { ...envelope(), receipt: { ...receipt(options), completed_at: value.created_at }, record: value };
};
const revocation = (options = {}) => ({ ...envelope(), receipt: { ...receipt({ ...options, action: 'revoke' }), idempotency_key: 'revoke_key' },
  record: record({ ...options, status: 'revoked' }) });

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

test('profiles require exact independent capability and compatible original handshake', () => {
  for (const capabilities of [[], ['run.observe'], ['desktop-generation.v1'], ['desktop-profiles.v2']]) {
    assert.throws(() => new DesktopProfileClient(binding, listening({ capabilities })), { code: 'PROFILE_CAPABILITY_UNAVAILABLE' });
  }
  for (const name of Object.keys(versions)) {
    assert.throws(() => new DesktopProfileClient(binding, listening({ versions: { ...versions, [name]: 9 } })),
      { code: 'PROFILE_PROTOCOL_INCOMPATIBLE' });
  }
  assert.throws(() => new DesktopProfileClient(binding, listening({ compatible: false })), { code: 'PROFILE_PROTOCOL_INCOMPATIBLE' });
  for (const changed of [{ host: 'localhost' }, { port: 1 }, { token: 'private' }, { injected: true }]) {
    assert.throws(() => new DesktopProfileClient({ ...binding, ...changed }, listening()), { code: 'PROFILE_BINDING_INVALID' });
  }
  const value = new DesktopProfileClient(binding, listening({ protocol_version: 2,
    capabilities: ['desktop.owner_watch', 'desktop-profiles.v1'],
    owner_watch: { transport: 'inherited_pipe', descriptor: 3, verified: true } }));
  assert.equal(value.instanceId, 'desktop_instance');
  assert.ok(!inspect(value).includes(token));
  value.close();
});

test('seven fixed POST routes carry only original authentication and non-secret requests in actual loopback HTTP', async () => {
  const seen = [];
  const results = {
    register: registration(), 'resolve-register': registration(), revoke: revocation(), 'resolve-revoke': revocation(),
    get: documents().RecordResult, list: documents().ProfilePage, history: documents().ProfileHistory,
  };
  const server = createServer(async (request, response) => {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks));
    seen.push({ path: request.url, method: request.method, authorization: request.headers.authorization, body });
    const operation = request.url.split('/').at(-1);
    response.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
    response.end(JSON.stringify(results[operation]));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  const value = new DesktopProfileClient({ ...binding, port }, listening({ port }));
  try {
    for (const [method, operation, request] of [['register', 'register', registerRequest()],
      ['resolveRegister', 'resolve-register', registerRequest()], ['revoke', 'revoke', revokeRequest()],
      ['resolveRevoke', 'resolve-revoke', revokeRequest()], ['get', 'get', getRequest()],
      ['list', 'list', listRequest()], ['history', 'history', historyRequest()]]) {
      assert.deepEqual(await value[method](request), results[operation]);
    }
    assert.deepEqual(seen.map((item) => item.path), Object.keys(results).map((operation) => `/desktop-profiles/v1/${operation}`));
    assert.ok(seen.every((item) => item.method === 'POST' && item.authorization === `Bearer ${token}`));
    assert.deepEqual(seen.map((item) => item.body), [registerRequest(), registerRequest(), revokeRequest(), revokeRequest(), getRequest(), listRequest(), historyRequest()]);
  } finally {
    value.close();
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
});

test('invalid shapes, outer instance, forbidden endpoint components and accessor authority never dispatch', async () => {
  let calls = 0;
  let getters = 0;
  const value = client(async () => { calls += 1; return json(registration()); });
  const accessor = Object.defineProperty({}, 'instance_id', { enumerable: true, get() { getters += 1; return 'desktop_instance'; } });
  for (const input of [null, {}, accessor, { ...registerRequest(), secret: 'FAKE_SECRET' },
    { ...registerRequest(), idempotency_key: 'with:punctuation' }]) {
    await assert.rejects(value.register(input), { code: 'PROFILES_INVALID_DOCUMENT' });
  }
  for (const endpoint of ['https://provider.example/v1/../v2', 'https://provider.example/%2e%2e',
    'https://provider.example//v1', 'https://user:pass@provider.example/v1', 'https://provider.example/v1?x=1',
    'https://provider.example/v1#fragment', 'http://localhost/v1', 'https://2130706433/v1',
    'https://0x7f000001/v1', 'https://provider.example\\v1']) {
    await assert.rejects(value.register({ ...registerRequest(), proposal: { ...proposal(), endpoint } }), { code: 'PROFILES_INVALID_DOCUMENT' });
  }
  await assert.rejects(value.register({ ...registerRequest(), instance_id: 'foreign' }), { code: 'PROFILE_INSTANCE_CHANGED' });
  for (const input of [{ ...listRequest(), limit: 0 }, { ...listRequest(), limit: 51 }, { ...listRequest(), after: 'invalid/cursor' }]) {
    await assert.rejects(value.list(input), { code: 'PROFILES_INVALID_DOCUMENT' });
  }
  assert.equal(calls, 0);
  assert.equal(getters, 0);
});

test('register and resolve-register compare canonical original proposal without normalizing invalid paths', async () => {
  const input = registerRequest();
  input.proposal.endpoint = 'HTTPS://Provider.Example:443/v1/';
  const value = client(async () => json(registration()));
  assert.deepEqual(await value.register(input), registration());
  assert.deepEqual(await value.resolveRegister(input), registration());
  const canonical = registration();
  canonical.record.proposal.endpoint = canonical.record.provider_binding.endpoint = 'https://[2001:db8::1]/v1';
  const ipv6 = { ...registerRequest(), proposal: { ...proposal(), endpoint: 'https://[2001:0DB8:0000:0000:0000:0000:0000:0001]:443/v1/' } };
  assert.deepEqual(await client(async () => json(canonical)).register(ipv6), canonical);
});

test('register receipts correlate action/key/config/version/proposal and preserve immutable caller input', async () => {
  for (const mutate of [
    (value) => { value.receipt.action = 'revoke'; }, (value) => { value.receipt.idempotency_key = 'foreign'; },
    (value) => { value.receipt.completed_at = '2026-12-07T00:02:00Z'; },
    (value) => { value.record.proposal.streaming = false; },
    (value) => { value.record.proposal.model_id = value.record.model_profile.model_id = 'foreign'; },
    (value) => { value.record.proposal.endpoint = value.record.provider_binding.endpoint = 'https://other.example/v1'; },
  ]) {
    const result = registration();
    mutate(result);
    for (const method of ['register', 'resolveRegister']) {
      await assert.rejects(client(async () => json(result))[method](registerRequest()), { code: 'PROFILE_EVIDENCE_MISMATCH' });
    }
  }
  for (const result of [registration({ config_id: 'foreign' }), registration({ version: 2 })]) {
    await assert.rejects(client(async () => json(result)).register(registerRequest()), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  }
  const original = registerRequest();
  assert.deepEqual(await client(async () => { original.proposal.model_id = 'changed after dispatch'; return json(registration()); }).register(original), registration());
  const historical = registration({ status: 'historical' });
  assert.deepEqual(await client(async () => json(historical)).resolveRegister(registerRequest()), historical);
});

test('resolve may observe no receipt while successful mutations require the original receipt', async () => {
  const absent = { ...envelope(), receipt: null, record: null };
  const value = client(async () => json(absent));
  assert.deepEqual(await value.resolveRegister(registerRequest()), absent);
  assert.deepEqual(await value.resolveRevoke(revokeRequest()), absent);
  await assert.rejects(value.register(registerRequest()), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  await assert.rejects(value.revoke(revokeRequest()), { code: 'PROFILE_EVIDENCE_MISMATCH' });
});

test('revoke and resolve-revoke bind action/key/config and exact expected version', async () => {
  for (const mutate of [(value) => { value.receipt.action = 'register'; },
    (value) => { value.receipt.idempotency_key = 'foreign'; },
    (value) => { value.instance_id = 'foreign'; }]) {
    const result = revocation();
    mutate(result);
    for (const method of ['revoke', 'resolveRevoke']) {
      await assert.rejects(client(async () => json(result))[method](revokeRequest()), { code: 'PROFILE_EVIDENCE_MISMATCH' });
    }
  }
  for (const result of [revocation({ config_id: 'foreign' }), revocation({ version: 2 })]) {
    await assert.rejects(client(async () => json(result)).revoke(revokeRequest()), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  }
});

test('get binds requested configuration and explicit version without replacing older original policy', async () => {
  const older = record({ version: 1, status: 'historical' });
  older.policy.timeout_seconds = 59;
  const result = { ...envelope(), record: older };
  assert.deepEqual(await client(async () => json(result)).get({ ...getRequest(), version: 1 }), result);
  await assert.rejects(client(async () => json(result)).get(getRequest()), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  await assert.rejects(client(async () => json(result)).get({ ...getRequest(), version: 2 }), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  await assert.rejects(client(async () => json({ ...envelope(), record: record({ config_id: 'foreign' }) })).get(getRequest()),
    { code: 'PROFILE_EVIDENCE_MISMATCH' });
  const absent = { ...envelope(), record: null };
  assert.deepEqual(await client(async () => json(absent)).get(getRequest()), absent);
});

test('list accepts short byte-bounded pages but enforces requested count and exclusive after position', async () => {
  const page = { ...envelope(), items: [record()], next_after: 'config_one' };
  assert.deepEqual(await client(async () => json(page)).list(listRequest()), page);
  const tail = { ...envelope(), items: [record()], next_after: null };
  assert.deepEqual(await client(async () => json(tail)).list({ ...listRequest(), limit: 1 }), tail);
  const invalid = [{ ...page, items: [record({ config_id: 'config_a' }), record({ config_id: 'config_b' })], next_after: 'config_b' },
    { ...page, instance_id: 'foreign' }];
  await assert.rejects(client(async () => json(invalid[0])).list({ ...listRequest(), limit: 1 }), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  await assert.rejects(client(async () => json(invalid[1])).list(listRequest()), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  await assert.rejects(client(async () => json(page)).list({ ...listRequest(), after: 'config_one' }), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  for (const items of [[record(), record()], [record({ config_id: 'z' }), record({ config_id: 'a' })], [record({ status: 'historical' })]]) {
    await assert.rejects(client(async () => json({ ...page, items })).list(listRequest()), { code: 'PROFILE_INVALID_RESPONSE' });
  }
  const empty = { ...envelope(), items: [], next_after: null };
  assert.deepEqual(await client(async () => json(empty)).list(listRequest()), empty);
});

test('history binds original configuration, ascending versions, requested count and exclusive after version', async () => {
  const page = { ...envelope(), config_id: 'config_one', items: [record({ version: 2, status: 'historical' })], next_after_version: 2 };
  assert.deepEqual(await client(async () => json(page)).history({ ...historyRequest(), after_version: 1 }), page);
  await assert.rejects(client(async () => json(page)).history({ ...historyRequest(), config_id: 'foreign' }), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  await assert.rejects(client(async () => json(page)).history({ ...historyRequest(), after_version: 2 }), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  const two = { ...page, items: [record({ version: 1, status: 'historical' }), record({ version: 2 })] };
  await assert.rejects(client(async () => json(two)).history({ ...historyRequest(), limit: 1 }), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  for (const result of [{ ...page, items: [record({ config_id: 'foreign', version: 2 })] },
    { ...page, items: [record({ version: 2 }), record({ version: 1 })], next_after_version: 1 },
    { ...page, next_after_version: 1 }]) {
    await assert.rejects(client(async () => json(result)).history(historyRequest()), { code: 'PROFILE_INVALID_RESPONSE' });
  }
});

test('fixed error envelopes expose only the validated code/status and never peer diagnostics', async () => {
  for (const [code, body] of [[409, { error_code: 'DESKTOP_PROFILE_IN_USE' }], [429, { error_code: 'DESKTOP_PROFILE_LIMIT' }],
    [401, { protocol_version: 1, error_code: 'AUTHENTICATION_REQUIRED' }], [413, { protocol_version: 1, error_code: 'PAYLOAD_TOO_LARGE' }]]) {
    await assert.rejects(client(async () => json(body, code)).get(getRequest()), (error) => {
      assert.ok(error instanceof ProfileHttpError);
      assert.equal(error.status, code);
      assert.equal(error.code, body.error_code);
      assert.equal(error.body, undefined);
      assert.equal(error.cause, undefined);
      return true;
    });
  }
  const marker = 'PRIVATE_PEER_DIAGNOSTIC';
  for (const [code, body] of [[409, { error_code: marker }], [409, { error_code: 'INVALID_REQUEST' }],
    [500, { protocol_version: 2, error_code: 'INTERNAL_ERROR' }], [503, { error_code: 'SERVICE_UNAVAILABLE', details: marker }]]) {
    await assert.rejects(client(async () => json(body, code)).get(getRequest()), (error) => {
      assert.equal(error.code, 'PROFILE_INVALID_RESPONSE');
      assert.ok(!inspect(error).includes(marker));
      assert.ok(!JSON.stringify(error).includes(token));
      return true;
    });
  }
});

test('unknown mutation outcomes make one request and resolve does not retry the mutation', async () => {
  const seen = [];
  const value = client(async (url) => { seen.push(url); if (url.endsWith('/register')) throw new Error('private');
    return json({ ...envelope(), receipt: null, record: null }); });
  await assert.rejects(value.register(registerRequest()), { code: 'PROFILE_NETWORK_ERROR' });
  assert.deepEqual(await value.resolveRegister(registerRequest()), { ...envelope(), receipt: null, record: null });
  assert.deepEqual(seen, ['register', 'resolve-register'].map((operation) => `http://127.0.0.1:45123/desktop-profiles/v1/${operation}`));
});

test('redirects, undeclared success, wrong final URL and missing response metadata cancel unread bodies', async () => {
  for (const scenario of ['redirect', 'redirected', 'url', 'status', 'type', 'cache']) {
    const source = stream();
    const response = raw(source.body, scenario === 'redirect' ? 307 : scenario === 'status' ? 201 : 200,
      scenario === 'type' ? { 'content-type': 'text/html' } : scenario === 'cache' ? { 'cache-control': 'public' } : {});
    if (scenario === 'redirected') Object.defineProperty(response, 'redirected', { value: true });
    if (scenario === 'url') Object.defineProperty(response, 'url', { value: 'https://untrusted.example/' });
    await assert.rejects(client(async () => response).get(getRequest()), {
      code: ['redirect', 'redirected', 'url'].includes(scenario) ? 'PROFILE_REDIRECT_REJECTED' : 'PROFILE_INVALID_RESPONSE',
    });
    assert.equal(source.cancellations, 1);
    assert.equal(response.body.locked, false);
  }
});

test('declared and streamed byte limits, strict UTF8/JSON and content length remain bounded', async () => {
  for (const length of ['262145', 'invalid', '-1', '9007199254740992']) {
    const source = stream();
    await assert.rejects(client(async () => raw(source.body, 200, { 'content-length': length })).get(getRequest()), { code: 'PROFILE_LIMIT_EXCEEDED' });
    assert.equal(source.cancellations, 1);
  }
  await assert.rejects(client(async () => raw(' '.repeat(262145))).get(getRequest()), { code: 'PROFILE_LIMIT_EXCEEDED' });
  await assert.rejects(client(async () => json(documents().RecordResult, 200, { 'content-length': '1' })).get(getRequest()),
    { code: 'PROFILE_INVALID_RESPONSE' });
  const valid = JSON.stringify(documents().RecordResult);
  for (const body of [new Uint8Array([0xff]), '\ufeff' + valid, valid + ' null',
    valid.replace('"profile_version":1', '"profile_version":1.0'),
    valid.replace('"selection_mode":"current_on_prepare"', '"selection_mode":"registered_only","selection_mode":"current_on_prepare"')]) {
    await assert.rejects(client(async () => raw(body)).get(getRequest()), { code: 'PROFILE_INVALID_RESPONSE' });
  }
});

test('retirement and cancellation dispose only the original channel and release listeners/readers', async () => {
  const source = stream();
  let calls = 0;
  const value = client(async () => { calls += 1; return raw(source.body); });
  const external = new AbortController();
  const request = value.get(getRequest(), external.signal);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(getEventListeners(external.signal, 'abort').length, 1);
  value.retire();
  await assert.rejects(request, { code: 'PROFILE_CLOSED' });
  assert.equal(getEventListeners(external.signal, 'abort').length, 0);
  assert.equal(source.cancellations, 1);
  assert.equal(source.body.locked, false);
  await assert.rejects(value.get(getRequest()), { code: 'PROFILE_CLOSED' });
  assert.equal(calls, 1);
});

test('bounded concurrency and already-cancelled callers refuse before dispatch then recover', async () => {
  const pending = Array.from({ length: 4 }, () => deferred());
  let calls = 0;
  const value = client(async () => calls < 4 ? pending[calls++].promise : (calls++, json(documents().RecordResult)));
  const aborted = new AbortController();
  aborted.abort();
  await assert.rejects(value.register(registerRequest(), aborted.signal), { code: 'PROFILE_CANCELLED' });
  assert.equal(calls, 0);
  const controllers = Array.from({ length: 4 }, () => new AbortController());
  const requests = controllers.map((controller) => value.get(getRequest(), controller.signal));
  const completed = Promise.all(requests.map((request) => assert.rejects(request, { code: 'PROFILE_CANCELLED' })));
  await assert.rejects(value.register(registerRequest()), { code: 'PROFILE_BUSY' });
  controllers.forEach((controller) => controller.abort());
  await completed;
  assert.deepEqual(await value.get(getRequest()), documents().RecordResult);
  assert.equal(calls, 5);
  pending.forEach((item) => item.resolve(json(documents().RecordResult)));
});

test('header/body deadlines are bounded and late response bodies are cancelled without another request', async () => {
  const pending = deferred();
  let calls = 0;
  const value = client(async () => { calls += 1; return pending.promise; }, { requestTimeoutMs: 10 });
  await assert.rejects(value.register(registerRequest()), { code: 'PROFILE_TIMEOUT' });
  const source = stream();
  pending.resolve(raw(source.body));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(source.cancellations, 1);
  assert.equal(calls, 1);
  const body = stream();
  await assert.rejects(client(async () => raw(body.body), { requestTimeoutMs: 10 }).get(getRequest()), { code: 'PROFILE_TIMEOUT' });
  assert.equal(body.cancellations, 1);
  assert.equal(body.body.locked, false);
});

test('fixed request options omit cookies, redirect following and generic command headers', async () => {
  let seen;
  const value = client(async (url, init) => { seen = { url, init }; return json(registration()); });
  await value.register(registerRequest());
  assert.equal(seen.url, 'http://127.0.0.1:45123/desktop-profiles/v1/register');
  assert.deepEqual(Object.keys(seen.init.headers).sort(), ['Accept', 'Authorization', 'Content-Type']);
  assert.equal(seen.init.redirect, 'manual');
  assert.equal(seen.init.credentials, 'omit');
  assert.equal(seen.init.cache, 'no-store');
  assert.equal(seen.init.method, 'POST');
});
