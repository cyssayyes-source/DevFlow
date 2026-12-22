import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { test } from 'node:test';
import { CombinedDesktopProfileClient, LogicalDesktopProfileClient, DesktopProfileClient, ProfileHttpError } from '../dist/electron/main/backend/profileClient.js';
import { DesktopLifecycleClient } from '../dist/electron/main/backend/lifecycleClient.js';
import { DesktopLifecycleCodec } from '../dist/electron/main/backend/lifecycleCodec.js';
import { documents, envelope, record, registration } from './combined-profile-fixtures.mjs';

const binding = { host: '127.0.0.1', port: 45123, token: 'ac'.repeat(32) };
const protocols = ['desktop-profiles.v1', 'desktop-profiles.v2', 'desktop-profiles.v3'];
function listening(capabilities = [protocols[2]], port = binding.port) {
  return { protocol_version: 1, launch_id: 'launch_one', instance_id: 'desktop_instance', host: binding.host, port,
    phase: 'listening', versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 }, capabilities,
    compatible: true, proof: 'b'.repeat(64) };
}
const json = (value, status = 200) => new Response(JSON.stringify(value), { status,
  headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } });
const client = (fetch, options = {}) => new CombinedDesktopProfileClient(binding, listening(), { fetch, ...options });
const request = (kind) => documents()[kind];
const lifecycle = (capabilities, fetch) => new DesktopLifecycleClient(binding, listening(capabilities), new DesktopLifecycleCodec(), { fetch });

test('v4 profile client pins the route and rejects v3 receipts even with the right instance', async () => {
  const calls = [];
  const response = registration();
  response.contract_version = 'desktop-profiles.v4';
  response.record.model_profile.capability_version = response.record.policy.policy_id = 'desktop-agent-compaction-v1';
  response.record.compaction_policy = { policy_id: 'formal-history-auto.v1', trigger_percent: 80, retain_recent_groups: 4 };
  response.record.compaction_instruction = { version: 'compaction.v1', sha256: 'd'.repeat(64) };
  const owner = lifecycle(['desktop-profiles.v4'], async (input) => {
    calls.push(new URL(input).pathname);
    return json(calls.length === 1 ? response : registration());
  });
  try {
    const client = owner.createCompactionProfilesClient();
    assert.throws(() => owner.createCombinedProfilesClient(), { code: 'PROFILE_CAPABILITY_UNAVAILABLE' });
    const body = { ...request('RegisterRequest'), idempotency_key: 'original_key', proposal: response.record.proposal };
    assert.deepEqual(await client.register(body), response);
    await assert.rejects(client.resolveRegister(body));
    assert.deepEqual(calls, ['/desktop-profiles/v4/register', '/desktop-profiles/v4/resolve-register']);
  } finally { owner.close(); }
});

test('combined profiles require their exact original capability and an independent lifecycle channel', () => {
  for (const capabilities of [[], protocols.slice(0, 2), ['desktop-generation.v2', 'run.control'], ['logical-observation.v1']]) {
    const owner = lifecycle(capabilities);
    assert.throws(() => owner.createCombinedProfilesClient(), { code: 'PROFILE_CAPABILITY_UNAVAILABLE' }); owner.close();
  }
  for (const Client of [DesktopProfileClient, LogicalDesktopProfileClient])
    assert.throws(() => new Client(binding, listening()), { code: 'PROFILE_CAPABILITY_UNAVAILABLE' });
  assert.throws(() => new CombinedDesktopProfileClient(binding, { ...listening(), compatible: false }), { code: 'PROFILE_PROTOCOL_INCOMPATIBLE' });
  assert.throws(() => new CombinedDesktopProfileClient({ ...binding, port: 45124 }, listening()), { code: 'PROFILE_BINDING_INVALID' });
  const owner = lifecycle(protocols), combined = owner.createCombinedProfilesClient();
  assert.equal(combined, owner.createCombinedProfilesClient());
  assert.notEqual(combined, owner.createProfilesClient()); assert.notEqual(combined, owner.createLogicalProfilesClient());
  owner.close(); assert.throws(() => owner.createCombinedProfilesClient(), { code: 'LIFECYCLE_CLOSED' });
});

test('real loopback uses seven fixed v3 routes with original replay, explicit CAS and three-policy history', async () => {
  const budget = registration({ logical: false, combined: false, status: 'historical' });
  const readOnly = record({ combined: false, version: 2, status: 'historical' });
  const current = registration({ version: 3 }); current.receipt.idempotency_key = 'combined_cas_key';
  const revoked = { ...current, receipt: { ...current.receipt, action: 'revoke', idempotency_key: 'revoke_key' },
    record: record({ version: 3, status: 'revoked' }) };
  const cases = [
    ['register', request('RegisterRequest'), budget],
    ['resolve-register', request('RegisterRequest'), budget],
    ['register', { ...request('RegisterRequest'), idempotency_key: 'combined_cas_key', proposal: current.record.proposal }, current],
    ['get', { ...request('GetRequest'), version: 2 }, { ...envelope(), record: readOnly }],
    ['list', request('ListRequest'), { ...envelope(), items: [current.record], next_after: null }],
    ['history', { ...request('HistoryRequest'), limit: 2 }, { ...envelope(), config_id: 'config_one', items: [budget.record, readOnly], next_after_version: 2 }],
    ['history', { ...request('HistoryRequest'), after_version: 2 }, { ...envelope(), config_id: 'config_one', items: [current.record], next_after_version: null }],
    ['revoke', { ...request('RevokeRequest'), expected_version: 3 }, revoked],
    ['resolve-revoke', { ...request('RevokeRequest'), expected_version: 3 }, revoked],
  ];
  const seen = [];
  const server = createServer(async (req, res) => {
    const chunks = []; for await (const chunk of req) chunks.push(chunk);
    seen.push({ path: req.url, method: req.method, authorization: req.headers.authorization,
      cookie: req.headers.cookie, body: JSON.parse(Buffer.concat(chunks).toString('utf8')) });
    res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
    res.end(JSON.stringify(cases[seen.length - 1]?.[2] ?? { error_code: 'INTERNAL_ERROR' }));
  });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  const port = server.address().port;
  const value = new CombinedDesktopProfileClient({ ...binding, port }, listening(undefined, port));
  try {
    for (const [operation, input, expected] of cases) {
      const method = ({ 'resolve-register': 'resolveRegister', 'resolve-revoke': 'resolveRevoke' })[operation] ?? operation;
      assert.deepEqual(await value[method](input), expected);
    }
    assert.deepEqual(seen, cases.map(([operation, input]) => ({ path: `/desktop-profiles/v3/${operation}`, method: 'POST',
      authorization: `Bearer ${binding.token}`, cookie: undefined, body: input })));
    assert.equal(budget.record.limits_mode, 'budget.v1'); assert.equal(budget.record.policy.policy_id, 'desktop-readonly-v1');
    assert.equal(readOnly.policy.policy_id, 'desktop-readonly-logical-v1');
    assert.equal(current.record.policy.policy_id, 'desktop-agent-logical-v1');
  } finally { value.close(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); }
});

test('registration selection remains metadata and unknown mutations resolve only the original nonsecret request', async () => {
  const metadata = { ...registration(), selection_mode: 'registered_only' };
  assert.equal((await client(async () => json(metadata)).register(request('RegisterRequest'))).selection_mode, 'registered_only');
  const seen = [], missing = { ...envelope(), receipt: null, record: null };
  const value = client(async (url, init) => {
    seen.push({ url, body: JSON.parse(Buffer.from(init.body).toString()) });
    if (seen.length === 1) throw new Error('private network failure'); return json(missing);
  });
  const input = request('RegisterRequest');
  await assert.rejects(value.register(input), { code: 'PROFILE_NETWORK_ERROR' });
  assert.deepEqual(await value.resolveRegister(input), missing);
  assert.deepEqual(seen, ['register', 'resolve-register'].map((operation) => ({ url: `http://127.0.0.1:45123/desktop-profiles/v3/${operation}`, body: input })));
  await assert.rejects(client(async () => json(missing)).register(input), { code: 'PROFILE_EVIDENCE_MISMATCH' });
});

test('same-schema responses must bind the original instance, key, proposal, version and exclusive page cursor', async () => {
  const valid = registration();
  for (const replacement of [{ ...valid, instance_id: 'foreign' },
    { ...valid, receipt: { ...valid.receipt, idempotency_key: 'foreign' } }, registration({ version: 2 }), registration({ config_id: 'foreign' })])
    await assert.rejects(client(async () => json(replacement)).register(request('RegisterRequest')), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  const page = { ...envelope(), items: [record()], next_after: 'config_one' };
  await assert.rejects(client(async () => json(page)).list({ ...request('ListRequest'), after: 'config_one' }), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  const history = { ...envelope(), config_id: 'config_one', items: [record({ combined: false, status: 'historical' }), record({ version: 2 })], next_after_version: 2 };
  for (const changes of [{ limit: 1 }, { after_version: 1 }, { config_id: 'foreign' }])
    await assert.rejects(client(async () => json(history)).history({ ...request('HistoryRequest'), ...changes }), { code: 'PROFILE_EVIDENCE_MISMATCH' });
  let calls = 0;
  await assert.rejects(client(async () => { calls++; return json(valid); }).register({ ...request('RegisterRequest'), instance_id: 'foreign' }), { code: 'PROFILE_INSTANCE_CHANGED' });
  assert.equal(calls, 0);
});

test('v3 never accepts a v2 envelope or retries a protocol mismatch through another version', async () => {
  await assert.rejects(client(async () => json({ ...documents().RecordResult, contract_version: 'desktop-profiles.v2' })).get(request('GetRequest')),
    { code: 'PROFILE_INVALID_RESPONSE' });
  const calls = [];
  const owner = lifecycle(protocols, async (url) => { calls.push(url); return json({ error_code: 'DESKTOP_PROFILE_PROTOCOL_MISMATCH' }, 409); });
  await assert.rejects(owner.createCombinedProfilesClient().get(request('GetRequest')), (error) => {
    assert.ok(error instanceof ProfileHttpError); assert.equal(error.code, 'DESKTOP_PROFILE_PROTOCOL_MISMATCH'); assert.equal(error.status, 409); return true;
  });
  assert.deepEqual(calls, ['http://127.0.0.1:45123/desktop-profiles/v3/get']); owner.close();
  await assert.rejects(client(async () => json({ error_code: 'DESKTOP_PROFILE_PROTOCOL_MISMATCH' }, 503)).get(request('GetRequest')), { code: 'PROFILE_INVALID_RESPONSE' });
});

test('root retirement aborts all three channels and disposes late bodies without accepting new requests', async () => {
  const pending = [];
  const owner = lifecycle(protocols, async (_url, init) => new Promise((resolve) => pending.push({ resolve, signal: init.signal })));
  const channels = [owner.createProfilesClient(), owner.createLogicalProfilesClient(), owner.createCombinedProfilesClient()];
  const requests = channels.map((channel) => channel.list(request('ListRequest'))); owner.retire();
  await Promise.all(requests.map((value) => assert.rejects(value, { code: 'PROFILE_CLOSED' })));
  assert.equal(pending.length, 3); assert.ok(pending.every(({ signal }) => signal.aborted));
  let cancelled = 0;
  for (const item of pending) item.resolve(new Response(new ReadableStream({ cancel() { cancelled++; } })));
  await new Promise((resolve) => setImmediate(resolve)); assert.equal(cancelled, 3);
  for (const channel of channels) await assert.rejects(channel.list(request('ListRequest')), { code: 'PROFILE_CLOSED' });
});

test('combined mutation timeout retains single dispatch', async () => {
  const calls = [];
  const value = client(async (url) => { calls.push(url); return new Promise(() => {}); }, { requestTimeoutMs: 10 });
  await assert.rejects(value.register(request('RegisterRequest')), { code: 'PROFILE_TIMEOUT' });
  assert.deepEqual(calls, ['http://127.0.0.1:45123/desktop-profiles/v3/register']); value.close();
});
