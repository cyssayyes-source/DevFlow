import assert from 'node:assert/strict';
import { createCipheriv, createDecipheriv, randomBytes, randomUUID } from 'node:crypto';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve, sep } from 'node:path';
import { test } from 'node:test';
import { LogicalDesktopAgent, NativeDesktopAgent } from '../dist/electron/main/backend/nativeDesktopAgent.js';
import { GenerationProfileJournal, validateProfileJournal } from '../dist/electron/main/backend/generationProfileJournal.js';
import { GenerationCredentialReader } from '../dist/electron/main/backend/generationCredentials.js';
import { ProviderCredentialVault } from '../dist/electron/main/providerCredentials.js';
import { LogicalDesktopProfileClient } from '../dist/electron/main/backend/profileClient.js';
import { LogicalDesktopGenerationClient } from '../dist/electron/main/backend/generationClient.js';
import { record, envelope, registration } from './logical-profile-fixtures.mjs';
import { record as oldRecord, envelope as oldEnvelope } from './profile-fixtures.mjs';
import { record as combinedRecord, envelope as combinedEnvelope } from './combined-profile-fixtures.mjs';
import { documents } from './logical-generation-fixtures.mjs';
import { run, prepareRequest as oldPrepareRequest } from './generation-fixtures.mjs';

const secret = 'FAKE_C103_LOGICAL_API_KEY';
const scope = { kind: 'environment', name: 'TEST_C103_KEY' };
const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };
function fixture(t, options = {}) {
  const calls = [], values = documents(options.provider ?? 'openai');
  const profileEnvelope = options.compaction ? () => ({ ...combinedEnvelope(), contract_version: 'desktop-profiles.v4' })
    : options.combined ? combinedEnvelope : envelope;
  const state = { current: (options.combined ? combinedRecord : record)({ provider: options.provider ?? 'openai' }), summary: values.PreparedGeneration,
    observed: values.GenerationStatus, mode: 'current_on_prepare', instance: 'desktop_instance' };
  if (options.compaction) {
    state.current.model_profile.capability_version = state.current.policy.policy_id = 'desktop-agent-compaction-v1';
    state.current.compaction_policy = { policy_id: 'formal-history-auto.v1', trigger_percent: 80, retain_recent_groups: 4 };
    state.current.compaction_instruction = { version: 'compaction.v1', sha256: 'd'.repeat(64) };
  }
  const profiles = { get instanceId() { return state.instance; },
    async register(request) { calls.push({ operation: 'register', request: structuredClone(request) }); return mutation(request); },
    async resolveRegister(request) { calls.push({ operation: 'resolve-register', request: structuredClone(request) }); return mutation(request); },
    async revoke(request) { calls.push({ operation: 'revoke-profile', request: structuredClone(request) });
      state.current = { ...state.current, status: 'revoked', revoked_at: '2026-12-07T00:02:00Z' }; return mutation(request, 'revoke'); },
    async resolveRevoke(request) { calls.push({ operation: 'resolve-revoke', request: structuredClone(request) }); return mutation(request, 'revoke'); },
    async get(request) { calls.push({ operation: 'get', request: structuredClone(request) });
      return { ...profileEnvelope(), instance_id: state.instance, selection_mode: state.mode, record: structuredClone(state.current) }; },
  };
  function mutation(request, action = 'register') {
    return { ...profileEnvelope(), instance_id: state.instance, selection_mode: state.mode, record: structuredClone(state.current),
      receipt: { action, idempotency_key: request.idempotency_key, config_id: state.current.proposal.config_id,
        config_version: state.current.profile_version, profile_sha256: state.current.profile_sha256,
        completed_at: action === 'register' ? state.current.created_at : state.current.revoked_at } };
  }
  function align() {
    for (const key of ['provider_binding', 'model_profile', 'tool_catalog', 'profile_id', 'profile_version', 'profile_sha256', 'capabilities']) {
      state.summary[key] = structuredClone(state.current[key]);
    }
    state.summary.thinking = state.current.proposal.thinking; state.summary.streaming = state.current.proposal.streaming;
  }
  align();
  const generation = { get instanceId() { return state.instance; },
    async prepare(request) {
      calls.push({ operation: 'prepare', request: structuredClone(request) });
      state.summary = { ...state.summary, instance_id: state.instance, request: structuredClone(request.request),
        idempotency_key: request.idempotency_key, status: { ...state.observed, instance_id: state.instance } };
      return structuredClone(state.summary);
    },
    async confirm(request) {
      assert.equal(request.secret, secret);
      calls.push({ operation: 'confirm', request: { ...request, secret: '<redacted>' } });
      state.observed = { ...state.observed, instance_id: state.instance, state: 'consumed', run: run(), confirmable: false,
        credential_state: 'installed', authorization: 'active', confirmation_id: request.confirmation_id,
        worker_state: 'finished', execution: 'started', observation_id: 2 };
      return structuredClone(state.observed);
    },
    async resolve(request) { calls.push({ operation: 'resolve', request: structuredClone(request) }); return structuredClone(state.observed); },
    async revoke(request) { calls.push({ operation: 'revoke-run', request: structuredClone(request) }); return structuredClone(state.observed); },
  };
  const settings = {
    context: () => ({ workspaceId: state.summary.workspace_id, sessionId: state.summary.session_id,
      canonicalRoot: state.summary.canonical_root, confirmationScope: state.summary.intent.confirmation_scope }),
    readiness: async () => ({ protocol_version: 1, instance_id: state.instance, phase: 'ready', health: 'healthy',
      health_revision: 1, compatible: true, admission_open: true, reason_code: null }),
    observeRun: async () => { throw new Error('unused'); },
    readCredential: (name) => { calls.push({ operation: 'credential', name }); return secret; },
    now: () => Date.parse('2026-12-07T00:01:00Z'), ...options.settings,
  };
  const agents = [];
  function agent(extra = {}) { const result = new LogicalDesktopAgent(profiles, generation, { ...settings, ...extra }, options.compaction ? 'desktop-profiles.v4' : options.combined ?? false); agents.push(result); return result; }
  t.after(() => agents.forEach((value) => value.close()));
  const register = (value, key = 'original_key', credential = scope) => value.register({ instance_id: state.instance,
    idempotency_key: key, proposal: structuredClone(state.current.proposal) }, credential);
  const request = (maxLoops = 4) => ({ ...values.PrepareRequest, instance_id: state.instance,
    request: { ...values.PrepareRequest.request, execution_limits: { mode: 'loop_only.v1', max_loops: maxLoops } } });
  return { state, settings, calls, profiles, generation, agent, register, request, align };
}
function storage() {
  const key = randomBytes(32);
  return { isEncryptionAvailable: () => true, getSelectedStorageBackend: () => 'test-aes-gcm',
    encryptString(text) {
      const iv = randomBytes(12), cipher = createCipheriv('aes-256-gcm', key, iv);
      const body = Buffer.concat([cipher.update(text, 'utf8'), cipher.final()]);
      return Buffer.concat([iv, cipher.getAuthTag(), body]);
    },
    decryptString(bytes) {
      const cipher = createDecipheriv('aes-256-gcm', key, bytes.subarray(0, 12)); cipher.setAuthTag(bytes.subarray(12, 28));
      return Buffer.concat([cipher.update(bytes.subarray(28)), cipher.final()]).toString('utf8');
    } };
}
async function directory(t) {
  const parent = resolve(tmpdir()), value = await mkdtemp(join(parent, 'devflow-c103-'));
  t.after(async () => {
    assert.ok(resolve(value).startsWith(parent + sep));
    await rm(value, { recursive: true, force: true });
  });
  return value;
}
function retained(result, credential = scope, pending = false) {
  const handle = randomUUID();
  return { handle, mutation: { operation: 'register', request: { instance_id: result.instance_id,
    idempotency_key: result.receipt.idempotency_key, proposal: result.record.proposal }, credential },
    result: pending ? null : { handle, outcome: 'observed', result } };
}
function legacyRegistration() {
  const value = registration({ logical: false });
  return { ...oldEnvelope(), receipt: value.receipt, record: oldRecord() };
}
const count = (f, operation) => f.calls.filter((call) => call.operation === operation).length;

test('compaction receipts survive restart, recheck live authority and reject a changed instruction', async (t) => {
  const f = fixture(t, { combined: true, compaction: true }), agent = f.agent();
  const observed = await f.register(agent);
  assert.equal(observed.result.contract_version, 'desktop-profiles.v4');
  const entries = validateProfileJournal(agent.profileHistory());
  const bad = structuredClone(entries);
  bad[0].result.result.record.compaction_instruction.sha256 = 'invalid';
  assert.throws(() => validateProfileJournal(bad), { code: 'GENERATION_PROFILE_STORAGE_FAILED' });
  const restored = f.agent({ profileJournal: { load: async () => entries, save: async () => {} } });
  const prepared = await restored.prepare('config_one', f.request(5));
  assert.equal(prepared.summary.profile_sha256, observed.result.record.profile_sha256);
  assert.equal(count(f, 'credential'), 0);
  assert.equal((await restored.start(prepared.handle)).status.execution, 'started');
  assert.equal(count(f, 'register'), 1);
  assert.equal(count(f, 'confirm'), 1);
  await assert.rejects(restored.selectProfile(combinedRecord(), scope), { code: 'GENERATION_CONFIG_UNTRUSTED' });
});

test('explicit combined main composition preserves its versioned profile and original single Send', async (t) => {
  const f = fixture(t, { combined: true }), agent = f.agent();
  const observed = await f.register(agent);
  assert.equal(observed.result.contract_version, 'desktop-profiles.v3');
  assert.equal(observed.result.record.policy.policy_id, 'desktop-agent-logical-v1');
  assert.deepEqual(validateProfileJournal(agent.profileHistory()), agent.profileHistory());
  const input = f.request(5), prepared = await agent.prepare('config_one', input);
  assert.deepEqual(prepared.summary.tool_catalog, observed.result.record.tool_catalog);
  assert.equal(count(f, 'credential'), 0);
  assert.equal((await agent.start(prepared.handle)).status.execution, 'started');
  await assert.rejects(agent.start(prepared.handle), { code: 'GENERATION_RESOLVE_ONLY' });
  assert.equal(count(f, 'credential'), 1); assert.equal(count(f, 'confirm'), 1);
});

for (const provider of ['openai', 'deepseek']) test(`${provider} main logical agent retains exact profile and maxLoops through one modal-free Send`, async (t) => {
  const f = fixture(t, { provider }), agent = f.agent({ showMessageBox: () => assert.fail('no modal') });
  const observed = await f.register(agent);
  assert.equal(observed.result.record.limits_mode, 'loop_only.v1');
  const input = f.request(7), item = await agent.prepare('config_one', input);
  assert.deepEqual(item.summary.request, input.request);
  assert.equal('budget' in item.summary.request, false);
  assert.equal(count(f, 'credential'), 0);
  await assert.rejects(agent.confirm(item.handle), { code: 'GENERATION_SEND_REQUIRED' });
  assert.equal((await agent.start(item.handle)).status.execution, 'started');
  await assert.rejects(agent.start(item.handle), { code: 'GENERATION_RESOLVE_ONLY' });
  assert.equal(count(f, 'credential'), 1); assert.equal(count(f, 'confirm'), 1);
  assert.equal(JSON.stringify(agent.profileHistory()).includes(secret), false);
});

test('a current budget replay is retained but only an explicit next logical version can enable Send', async (t) => {
  const f = fixture(t), agent = f.agent();
  f.state.current = record({ logical: false });
  const old = await f.register(agent);
  assert.equal(old.result.registration_mode, 'loop_only.v1');
  assert.equal(old.result.record.limits_mode, 'budget.v1');
  await assert.rejects(agent.prepare('config_one', f.request()), { code: 'GENERATION_CONFIG_UNTRUSTED' });
  await assert.rejects(agent.selectProfile(f.state.current, scope), { code: 'GENERATION_CONFIG_UNTRUSTED' });
  assert.equal(count(f, 'prepare'), 0); assert.equal(count(f, 'credential'), 0);
  f.state.current = record({ version: 2 }); f.align();
  const changed = await f.register(agent, 'explicit_next_version');
  assert.equal(changed.result.record.profile_version, 2);
  assert.deepEqual(await agent.resolveMutation(old.handle), old);
  const item = await agent.prepare('config_one', f.request());
  assert.equal(item.summary.profile_version, 2);
  assert.equal((await agent.start(item.handle)).outcome, 'observed');
  assert.equal(count(f, 'register'), 2);
});

test('encrypted mixed history reopens unchanged without restoring old Send authority or rewriting the file', async (t) => {
  const root = await directory(t), encrypted = storage(), journal = new GenerationProfileJournal(root, encrypted);
  const first = retained(legacyRegistration()), secondResult = registration({ version: 2 });
  secondResult.receipt.idempotency_key = 'logical_next_key';
  const second = retained(secondResult), original = [first, second];
  await journal.save(original);
  const bytes = await readFile(join(root, 'profiles.bin'));
  assert.equal(bytes.includes(Buffer.from('credential_one')), false);
  const reopened = new GenerationProfileJournal(root, encrypted);
  assert.deepEqual(await reopened.load(), original);
  const f = fixture(t), agent = f.agent({ profileJournal: reopened });
  assert.deepEqual(await agent.restoreProfiles(), original);
  assert.deepEqual(await agent.resolveMutation(first.handle), first.result);
  assert.equal(f.calls.length, 0);
  f.state.current = record({ version: 2 }); f.align();
  const item = await agent.prepare('config_one', f.request());
  assert.equal(item.summary.profile_version, 2); assert.equal(count(f, 'get'), 1);
  assert.equal(count(f, 'register'), 0); assert.equal(count(f, 'credential'), 0);
  assert.deepEqual(await readFile(join(root, 'profiles.bin')), bytes);
});

test('legacy-only encrypted history remains readable in logical composition and never receives an automatic upgrade', async (t) => {
  const root = await directory(t), encrypted = storage(), journal = new GenerationProfileJournal(root, encrypted);
  const entry = retained(legacyRegistration()); await journal.save([entry]);
  const f = fixture(t), agent = f.agent({ profileJournal: journal });
  assert.deepEqual(await agent.restoreProfiles(), [entry]);
  await assert.rejects(agent.prepare('config_one', f.request()), { code: 'GENERATION_CONFIG_UNTRUSTED' });
  assert.equal(f.calls.length, 0);
  assert.deepEqual(await journal.load(), [entry]);
});

test('a lost original v1 registration reopens under a new instance as resolve-only and retains its old mode', async (t) => {
  const root = await directory(t), encrypted = storage(), journal = new GenerationProfileJournal(root, encrypted);
  const pending = retained(legacyRegistration(), scope, true); await journal.save([pending]);
  const f = fixture(t); f.state.instance = 'next_instance'; f.state.current = record({ logical: false });
  const agent = f.agent({ profileJournal: journal });
  const restored = await agent.restoreProfiles();
  assert.equal(restored[0].result.outcome, 'unknown');
  await assert.rejects(f.register(agent, 'substitute_key'), { code: 'GENERATION_PROFILE_OUTCOME_PENDING' });
  const resolved = await agent.resolveMutation(pending.handle);
  assert.equal(resolved.result.record.limits_mode, 'budget.v1');
  assert.deepEqual(f.calls[0], { operation: 'resolve-register', request: { ...pending.mutation.request, instance_id: 'next_instance' } });
  assert.equal(count(f, 'register'), 0);
  await assert.rejects(agent.prepare('config_one', f.request()), { code: 'GENERATION_CONFIG_UNTRUSTED' });
  assert.equal((await journal.load())[0].mutation.request.instance_id, 'desktop_instance');
});

test('the v1 agent can read mixed stored diagnostics but cannot select a v2 record for legacy generation', async (t) => {
  const f = fixture(t), entry = retained(registration());
  const agent = new NativeDesktopAgent(f.profiles, f.generation, { ...f.settings,
    profileJournal: { async load() { return [entry]; }, async save() { assert.fail('no rewrite'); } } });
  t.after(() => agent.close());
  assert.deepEqual(await agent.restoreProfiles(), [entry]);
  await assert.rejects(agent.prepare('config_one', oldPrepareRequest()), { code: 'GENERATION_CONFIG_UNTRUSTED' });
  assert.equal(f.calls.length, 0);
});

test('logical profile changes before preparation cannot replace retained model, hash, catalog or streaming facts', async (t) => {
  for (const mutate of [(s) => { s.profile_sha256 = 'f'.repeat(64); }, (s) => { s.tool_catalog.catalog_digest = 'f'.repeat(64); },
    (s) => { s.model_profile.model_id = 'another_model'; }, (s) => { s.streaming = false; }]) {
    const f = fixture(t), agent = f.agent(); await f.register(agent); mutate(f.state.summary);
    await assert.rejects(agent.prepare('config_one', f.request()), { code: 'GENERATION_CONFIG_UNTRUSTED' });
    assert.equal(count(f, 'credential'), 0); assert.equal(count(f, 'confirm'), 0);
  }
});

test('pending profile writes must finish before HTTP and lost write acknowledgement cannot grant logical Send', async (t) => {
  for (const failureAt of [1, 2]) {
    const f = fixture(t); let writes = 0, stored = [];
    const journal = { async load() { return stored; }, async save(value) {
      stored = structuredClone(value); if (++writes === failureAt) throw new Error('lost durable acknowledgement');
    } };
    const agent = f.agent({ profileJournal: journal });
    await assert.rejects(f.register(agent), { code: 'GENERATION_PROFILE_STORAGE_FAILED' });
    assert.equal(count(f, 'register'), failureAt - 1);
    await assert.rejects(agent.prepare('config_one', f.request()), { code: 'GENERATION_PROFILE_STORAGE_FAILED' });
    assert.equal(count(f, 'credential'), 0);
    const reopened = f.agent({ profileJournal: { async load() { return stored; }, async save() {} } });
    const entries = await reopened.restoreProfiles();
    if (failureAt === 1) assert.equal(entries[0].result.outcome, 'unknown');
    else assert.equal(entries[0].result.outcome, 'observed');
    assert.equal(count(f, 'register'), failureAt - 1);
  }
});

test('close or selection invalidation during fresh profile lookup cannot install a late mapping', async (t) => {
  for (const action of ['close', 'invalidate']) {
    const f = fixture(t), pending = deferred(), entered = deferred(), agent = f.agent();
    f.profiles.get = async () => { entered.resolve(); return pending.promise; };
    const selecting = agent.selectProfile(f.state.current, scope); await entered.promise;
    agent[action](); pending.resolve({ ...envelope(), record: f.state.current });
    await assert.rejects(selecting, { code: action === 'close' ? 'GENERATION_CLOSED' : 'GENERATION_CONFIG_UNTRUSTED' });
    assert.equal(count(f, 'credential'), 0); assert.equal(count(f, 'confirm'), 0);
  }
});

test('mode substitution, mismatched receipts and forbidden journal members refuse without overwriting original history', async (t) => {
  const root = await directory(t), encrypted = storage(), journal = new GenerationProfileJournal(root, encrypted);
  const original = [retained(legacyRegistration()), retained({ ...registration({ version: 2 }),
    receipt: { ...registration({ version: 2 }).receipt, idempotency_key: 'next_key' } })];
  await journal.save(original); const bytes = await readFile(join(root, 'profiles.bin'));
  for (const change of [(entries) => { entries[1].result.result.contract_version = 'desktop-profiles.v99'; },
    (entries) => { entries[1].result.result.record.limits_mode = 'budget.v1'; },
    (entries) => { entries[1].result.result.record.model_profile.capability_version = 'foreign'; },
    (entries) => { entries[1].result.result.receipt.config_version = 3; },
    (entries) => { entries[0].mutation.credential.secret = secret; },
    (entries) => { delete entries[1].result.result.contract_version; }]) {
    const changed = structuredClone(original); change(changed);
    assert.throws(() => validateProfileJournal(changed), { code: 'GENERATION_PROFILE_STORAGE_FAILED' });
    await assert.rejects(async () => journal.save(changed), { code: 'GENERATION_PROFILE_STORAGE_FAILED' });
    assert.deepEqual(await readFile(join(root, 'profiles.bin')), bytes);
  }
});

test('profile replacement or revoke retires old logical Send while retaining exact original receipt resolution', async (t) => {
  const f = fixture(t), agent = f.agent(); await f.register(agent);
  const item = await agent.prepare('config_one', f.request());
  f.state.current = record({ version: 2 }); await f.register(agent, 'replacement');
  await assert.rejects(async () => agent.start(item.handle), { code: 'GENERATION_CONFIG_UNTRUSTED' });
  assert.equal((await agent.resolve(item.handle)).intent.intent_id, item.summary.intent.intent_id);
  assert.equal(count(f, 'credential'), 0);
  f.align();
  const next = await agent.prepare('config_one', { ...f.request(), idempotency_key: 'new_run' });
  await agent.revokeProfile({ instance_id: f.state.instance, config_id: 'config_one', expected_version: 2, idempotency_key: 'revoke_key' });
  await assert.rejects(async () => agent.start(next.handle), { code: 'GENERATION_CONFIG_UNTRUSTED' });
  assert.equal(count(f, 'confirm'), 0);
});

test('real loopback profile and generation clients reopen encrypted API Key mapping then send once and only resolve a lost reply', async (t) => {
  const root = await directory(t), encrypted = storage(), vaultDir = join(root, 'vault'), journalDir = join(root, 'journal');
  const vault = new ProviderCredentialVault(vaultDir, encrypted);
  const saved = await vault.save({ protocol: 'openai-compatible', baseUrl: 'https://provider.example/v1', apiKey: secret });
  assert.equal(saved.ok, true);
  const source = { kind: 'vault', reference: saved.credentialRef, protocol: 'openai-compatible', baseUrl: 'https://provider.example/v1' };
  const f = fixture(t), requests = [];
  const server = createServer(async (req, res) => {
    const chunks = []; for await (const chunk of req) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    assert.equal(req.headers.authorization, `Bearer ${'a'.repeat(64)}`);
    requests.push({ path: req.url, body: { ...body, ...(body.secret ? { secret: '<redacted>' } : {}) } });
    const operation = req.url.split('/').at(-1), isProfile = req.url.startsWith('/desktop-profiles/v2/');
    let result;
    if (isProfile && operation === 'register') result = await f.profiles.register(body);
    else if (isProfile && operation === 'get') result = await f.profiles.get(body);
    else if (!isProfile && operation === 'prepare') result = await f.generation.prepare(body);
    else if (!isProfile && operation === 'confirm') { await f.generation.confirm(body); res.destroy(); return; }
    else if (!isProfile && operation === 'resolve') result = await f.generation.resolve(body);
    else { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }); res.end(JSON.stringify(result));
  });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  const binding = { host: '127.0.0.1', port: server.address().port, token: 'a'.repeat(64) };
  const listening = { protocol_version: 1, launch_id: 'launch_one', instance_id: f.state.instance, host: binding.host, port: binding.port,
    phase: 'listening', versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 },
    capabilities: ['desktop-profiles.v2', 'desktop-generation.v2'], compatible: true, proof: 'b'.repeat(64) };
  const profiles = new LogicalDesktopProfileClient(binding, listening), generation = new LogicalDesktopGenerationClient(binding, listening);
  let reads = 0;
  const reader = new GenerationCredentialReader({ async read(reference, target) {
    reads++; return new ProviderCredentialVault(vaultDir, encrypted).read(reference, target);
  } }, () => assert.fail('must not read environment'));
  const options = { ...f.settings, readCredential: () => assert.fail('must use original vault reference'),
    resolveCredential: reader.read.bind(reader), profileJournal: new GenerationProfileJournal(journalDir, encrypted) };
  const first = new LogicalDesktopAgent(profiles, generation, options);
  let reopened;
  try {
    await f.register(first, 'original_key', source); assert.equal(reads, 0); first.close();
    reopened = new LogicalDesktopAgent(profiles, generation, { ...options, profileJournal: new GenerationProfileJournal(journalDir, encrypted) });
    const history = await reopened.restoreProfiles(); assert.equal(history[0].mutation.credential.reference, saved.credentialRef);
    const item = await reopened.prepare('config_one', f.request(9));
    assert.equal((await reopened.start(item.handle)).outcome, 'unknown');
    assert.equal((await reopened.resolve(item.handle)).execution, 'started');
    await assert.rejects(reopened.start(item.handle), { code: 'GENERATION_RESOLVE_ONLY' });
    assert.equal(reads, 1);
    assert.deepEqual(requests.map((request) => request.path), ['/desktop-profiles/v2/register', '/desktop-profiles/v2/get',
      '/desktop-generation/v2/prepare', '/desktop-generation/v2/resolve', '/desktop-generation/v2/confirm', '/desktop-generation/v2/resolve']);
    assert.equal(requests[2].body.request.execution_limits.max_loops, 9);
    assert.equal(JSON.stringify(await options.profileJournal.load()).includes(secret), false);
    assert.equal((await readFile(join(journalDir, 'profiles.bin'))).includes(Buffer.from(secret)), false);
  } finally {
    first.close(); reopened?.close(); profiles.close(); generation.close(); server.closeAllConnections();
    await new Promise((done) => server.close(done));
  }
});
