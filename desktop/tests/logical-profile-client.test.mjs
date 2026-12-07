import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { test } from 'node:test';
import { LogicalDesktopProfileClient, DesktopProfileClient, ProfileHttpError } from '../dist/electron/main/backend/profileClient.js';
import { DesktopLifecycleClient } from '../dist/electron/main/backend/lifecycleClient.js';
import { DesktopLifecycleCodec } from '../dist/electron/main/backend/lifecycleCodec.js';
import { documents, envelope, record, registration } from './logical-profile-fixtures.mjs';

const binding = { host: '127.0.0.1', port: 45123, token: 'ac'.repeat(32) };
function listening(capabilities = ['desktop-profiles.v2'], port = binding.port) {
  return { protocol_version: 1, launch_id: 'launch_one', instance_id: 'desktop_instance', host: binding.host, port,
    phase: 'listening', versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 }, capabilities,
    compatible: true, proof: 'b'.repeat(64) };
}
const json = (value, status = 200) => new Response(JSON.stringify(value), { status,
  headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } });
const client = (fetch, options = {}) => new LogicalDesktopProfileClient(binding, listening(), { fetch, ...options });
const request = (kind) => documents()[kind];
const lifecycle = (capabilities, fetch) => new DesktopLifecycleClient(binding, listening(capabilities), new DesktopLifecycleCodec(), { fetch });

test('logical profile access requires its own compatible original handshake and never falls back to v1', () => {
  for (const capabilities of [[], ['desktop-profiles.v1'], ['desktop-generation.v2'], ['logical-observation.v1']]) {
    const owner = lifecycle(capabilities);
    assert.throws(() => owner.createLogicalProfilesClient(), { code: 'PROFILE_CAPABILITY_UNAVAILABLE' });
    owner.close();
  }
  assert.throws(() => new DesktopProfileClient(binding, listening()), { code: 'PROFILE_CAPABILITY_UNAVAILABLE' });
  assert.throws(() => new LogicalDesktopProfileClient(binding, { ...listening(), compatible: false }), { code: 'PROFILE_PROTOCOL_INCOMPATIBLE' });
  assert.throws(() => new LogicalDesktopProfileClient({ ...binding, port: 45124 }, listening()), { code: 'PROFILE_BINDING_INVALID' });
  const owner = lifecycle(['desktop-profiles.v1', 'desktop-profiles.v2']);
  const logical = owner.createLogicalProfilesClient();
  assert.equal(logical, owner.createLogicalProfilesClient());
  assert.notEqual(logical, owner.createProfilesClient());
  owner.close();
  assert.throws(() => owner.createLogicalProfilesClient(), { code: 'LIFECYCLE_CLOSED' });
});

test('actual loopback uses all seven fixed v2 POSTs and retains an old receipt before explicit CAS changes mode', async () => {
  const old = registration({ logical: false, status: 'historical' });
  const current = registration({ version: 2 });
  current.receipt.idempotency_key = 'next_version_key';
  const revoked = { ...current, receipt: { ...current.receipt, action: 'revoke', idempotency_key: 'revoke_key' },
    record: record({ version: 2, status: 'revoked' }) };
  const cases = [
    ['register', request('RegisterRequest'), old],
    ['resolve-register', request('RegisterRequest'), old],
    ['register', { ...request('RegisterRequest'), idempotency_key: 'next_version_key', proposal: current.record.proposal }, current],
    ['get', { ...request('GetRequest'), version: 1 }, { ...envelope(), record: old.record }],
    ['list', request('ListRequest'), { ...envelope(), items: [current.record], next_after: null }],
    ['history', request('HistoryRequest'), { ...envelope(), config_id: 'config_one', items: [old.record, current.record], next_after_version: null }],
    ['revoke', { ...request('RevokeRequest'), expected_version: 2 }, revoked],
    ['resolve-revoke', { ...request('RevokeRequest'), expected_version: 2 }, revoked],
  ];
  const seen = [];
  const server = createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    seen.push({ path: req.url, method: req.method, authorization: req.headers.authorization,
      cookie: req.headers.cookie, body: JSON.parse(Buffer.concat(chunks).toString('utf8')) });
    const value = cases[seen.length - 1]?.[2] ?? { error_code: 'INTERNAL_ERROR' };
    res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
    res.end(JSON.stringify(value));
  });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  const port = server.address().port;
  const value = new LogicalDesktopProfileClient({ ...binding, port }, listening(undefined, port));
  try {
    for (const [operation, input, expected] of cases) {
      const method = ({ 'resolve-register': 'resolveRegister', 'resolve-revoke': 'resolveRevoke' })[operation] ?? operation;
      const result = await value[method](input);
      assert.deepEqual(result, expected);
      assert.equal(result.registration_mode, 'loop_only.v1');
      if (result.record) assert.equal(result.record.limits_mode, expected.record.limits_mode);
    }
    assert.deepEqual(seen.map(({ path, method, authorization, cookie, body }) => ({ path, method, authorization, cookie, body })),
      cases.map(([operation, input]) => ({ path: `/desktop-profiles/v2/${operation}`, method: 'POST',
        authorization: `Bearer ${binding.token}`, cookie: undefined, body: input })));
    assert.equal(seen.length, 8);
  } finally { value.close(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); }
});

test('registered-only success remains metadata and null resolution remains unknown', async () => {
  const registered = { ...registration(), selection_mode: 'registered_only' };
  const value = client(async () => json(registered));
  assert.equal((await value.register(request('RegisterRequest'))).selection_mode, 'registered_only');
  assert.equal(Object.hasOwn(registered, 'active'), false);
  const missing = { ...envelope(), receipt: null, record: null };
  assert.deepEqual(await client(async () => json(missing)).resolveRegister(request('RegisterRequest')), missing);
  await assert.rejects(client(async () => json(missing)).register(request('RegisterRequest')), { code: 'PROFILE_EVIDENCE_MISMATCH' });
});

test('unknown registration sends once and secretless resolution keeps exact original key and proposal', async () => {
  const seen = [];
  const value = client(async (url, init) => {
    seen.push({ url, body: JSON.parse(Buffer.from(init.body).toString()) });
    if (seen.length === 1) throw new Error('private transport failure');
    return json({ ...envelope(), receipt: null, record: null });
  });
  const input = request('RegisterRequest');
  await assert.rejects(value.register(input), { code: 'PROFILE_NETWORK_ERROR' });
  await value.resolveRegister(input);
  assert.deepEqual(seen, ['register', 'resolve-register'].map((operation) => ({
    url: `http://127.0.0.1:45123/desktop-profiles/v2/${operation}`, body: input })));
});

test('original request evidence cannot be replaced by a valid response for another key or version', async () => {
  const valid = registration();
  for (const replacement of [{ ...valid, instance_id: 'other_instance' },
    { ...valid, receipt: { ...valid.receipt, idempotency_key: 'other_key' } }, registration({ version: 2 }),
    registration({ config_id: 'other_config' })]) {
    await assert.rejects(client(async () => json(replacement)).register(request('RegisterRequest')), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  }
  const value = { ...envelope(), record: record({ version: 2 }) };
  await assert.rejects(client(async () => json(value)).get({ ...request('GetRequest'), version: 1 }), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  let calls = 0;
  await assert.rejects(client(async () => { calls++; return json(valid); }).register({ ...request('RegisterRequest'), instance_id: 'foreign' }),
    { code: 'PROFILE_INSTANCE_CHANGED' });
  assert.equal(calls, 0);
});

test('mixed pages preserve exclusive cursors and enforce original requested config and item limits', async () => {
  const history = { ...envelope(), config_id: 'config_one', items: [record({ logical: false, status: 'historical' }),
    record({ version: 2 })], next_after_version: 2 };
  assert.deepEqual(await client(async () => json(history)).history(request('HistoryRequest')), history);
  for (const changed of [{ ...request('HistoryRequest'), config_id: 'foreign' }, { ...request('HistoryRequest'), limit: 1 },
    { ...request('HistoryRequest'), after_version: 1 }]) {
    await assert.rejects(client(async () => json(history)).history(changed), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  }
  const page = { ...envelope(), items: [record({ logical: false })], next_after: 'config_one' };
  assert.deepEqual(await client(async () => json(page)).list(request('ListRequest')), page);
  await assert.rejects(client(async () => json(page)).list({ ...request('ListRequest'), after: 'config_one' }), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  await assert.rejects(client(async () => json({ ...page, next_after: 'foreign' })).list(request('ListRequest')), { code: 'PROFILE_INVALID_RESPONSE' });
});

test('protocol mismatch stays a validated 409 without fallback, migration or transport retry', async () => {
  for (const Client of [LogicalDesktopProfileClient, DesktopProfileClient]) {
    const calls = [];
    const value = new Client(binding, listening(['desktop-profiles.v1', 'desktop-profiles.v2']), { fetch: async (url) => {
      calls.push(url); return json({ error_code: 'DESKTOP_PROFILE_PROTOCOL_MISMATCH' }, 409);
    } });
    await assert.rejects(value.get(request('GetRequest')), (error) => {
      assert.ok(error instanceof ProfileHttpError); assert.equal(error.status, 409);
      assert.equal(error.code, 'DESKTOP_PROFILE_PROTOCOL_MISMATCH'); return true;
    });
    assert.equal(calls.length, 1);
  }
  await assert.rejects(client(async () => json({ error_code: 'DESKTOP_PROFILE_PROTOCOL_MISMATCH' }, 503)).get(request('GetRequest')),
    { code: 'PROFILE_INVALID_RESPONSE' });
});

test('v2 response metadata and strict JSON cannot be erased by the HTTP boundary', async () => {
  const valid = JSON.stringify(documents().RecordResult);
  for (const body of ['\ufeff' + valid, valid.replace('"profile_version":1', '"profile_version":1e0'),
    valid.replace('"registration_mode":"loop_only.v1"', '"registration_mode":"budget.v1","registration_mode":"loop_only.v1"')]) {
    await assert.rejects(client(async () => new Response(body, { headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } }))
      .get(request('GetRequest')), { code: 'PROFILE_INVALID_RESPONSE' });
  }
  const missing = documents().RecordResult; delete missing.contract_version;
  await assert.rejects(client(async () => json(missing)).get(request('GetRequest')), { code: 'PROFILE_INVALID_RESPONSE' });
});

test('original lifecycle retirement aborts both profile versions and refuses late or new work', async () => {
  const pending = [];
  const owner = lifecycle(['desktop-profiles.v1', 'desktop-profiles.v2'], async (_url, init) => new Promise((resolve) => {
    pending.push({ resolve, signal: init.signal });
  }));
  const old = owner.createProfilesClient(), value = owner.createLogicalProfilesClient();
  const requests = [old.list(request('ListRequest')), value.list(request('ListRequest'))];
  owner.retire();
  await Promise.all(requests.map((result) => assert.rejects(result, { code: 'PROFILE_CLOSED' })));
  assert.equal(pending.length, 2);
  assert.ok(pending.every(({ signal }) => signal.aborted));
  let cancelled = 0;
  for (const item of pending) item.resolve(new Response(new ReadableStream({ cancel() { cancelled++; } })));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(cancelled, 2);
  await assert.rejects(value.list(request('ListRequest')), { code: 'PROFILE_CLOSED' });
});

test('logical mutation timeout preserves one dispatch and makes no automatic retry', async () => {
  const urls = [];
  const value = client(async (url) => { urls.push(url); return new Promise(() => {}); }, { requestTimeoutMs: 10 });
  await assert.rejects(value.register(request('RegisterRequest')), { code: 'PROFILE_TIMEOUT' });
  assert.deepEqual(urls, ['http://127.0.0.1:45123/desktop-profiles/v2/register']);
  value.close();
});
