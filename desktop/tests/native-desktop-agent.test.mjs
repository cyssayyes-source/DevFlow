import assert from 'node:assert/strict';
import { test } from 'node:test';
import { NativeDesktopAgent } from '../dist/electron/main/backend/nativeDesktopAgent.js';
import { ProfileHttpError } from '../dist/electron/main/backend/profileClient.js';
import { record, receipt, envelope, documents } from './profile-fixtures.mjs';
import { prepared, prepareRequest, status, run } from './generation-fixtures.mjs';

const env = 'TEST_NATIVE_AGENT_KEY';
const secret = 'FAKE_native_agent_secret';
function deferred() { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; }
function fixture() {
  const calls = [];
  let current = record();
  let summary = prepared();
  let observed = status();
  let mode = 'current_on_prepare';
  const profiles = { instanceId: 'desktop_instance',
    async register(request) { calls.push(['register', structuredClone(request)]); return mutation(request); },
    async resolveRegister(request) { calls.push(['resolveRegister', structuredClone(request)]); return mutation(request); },
    async revoke(request) { calls.push(['revokeProfile', structuredClone(request)]); current = { ...current, status: 'revoked', revoked_at: '2026-12-07T00:01:00Z' }; return mutation(request, 'revoke'); },
    async resolveRevoke(request) { calls.push(['resolveRevoke', structuredClone(request)]); return mutation(request, 'revoke'); },
    async get(request) { calls.push(['get', request]); return { ...envelope(), selection_mode: mode, record: structuredClone(current) }; },
  };
  function mutation(request, action = 'register') {
    return { ...envelope(), selection_mode: mode, record: structuredClone(current),
      receipt: { ...receipt({ action, version: current.profile_version }), idempotency_key: request.idempotency_key } };
  }
  const generation = { instanceId: 'desktop_instance',
    async prepare(request) {
      calls.push(['prepare', structuredClone(request)]);
      return structuredClone({ ...summary, request: request.request, idempotency_key: request.idempotency_key });
    },
    async resolve(request) { calls.push(['resolve', request]); return structuredClone(observed); },
    async confirm(request) {
      calls.push(['confirm', request.secret]);
      observed = { ...observed, state: 'consumed', run: run(), confirmable: false, authorization: 'active',
        credential_state: 'installed', confirmation_id: request.confirmation_id, worker_state: 'finished', execution: 'started' };
      return observed;
    },
    async revoke(request) { calls.push(['revokeRun', request]); return observed; },
  };
  const options = {
    context: () => ({ workspaceId: summary.workspace_id, sessionId: summary.session_id, canonicalRoot: summary.canonical_root,
      rootIdentity: summary.root_identity, confirmationScope: summary.intent.confirmation_scope }),
    readiness: async () => ({ protocol_version: 1, instance_id: 'desktop_instance', phase: 'ready', health: 'healthy',
      health_revision: 1, compatible: true, admission_open: true, reason_code: null }),
    observeRun: async () => { throw new Error('unused'); },
    showMessageBox: async (value) => { calls.push(['dialog', value]); return { response: 1 }; },
    readCredential: (name) => { calls.push(['secret', name]); return secret; },
    now: () => Date.parse('2026-12-07T00:01:00Z'),
  };
  function align() {
    for (const key of ['provider_binding', 'model_profile', 'profile_id', 'profile_version', 'profile_sha256', 'capabilities', 'tool_catalog']) summary[key] = structuredClone(current[key]);
    summary.thinking = current.proposal.thinking;
    summary.streaming = current.proposal.streaming;
  }
  align();
  const agent = new NativeDesktopAgent(profiles, generation, options);
  return { agent, calls, profiles, generation, options, get current() { return current; },
    setCurrent(value) { current = value; }, setMode(value) { mode = value; }, align,
    summary, register: (key = 'original_key') => agent.register({ ...documents().RegisterRequest, idempotency_key: key, proposal: current.proposal }, env) };
}

test('main registration binds original profile/env; each Run uses native approval before one secret read', async () => {
  const f = fixture();
  assert.equal((await f.register()).outcome, 'observed');
  assert.equal(f.calls.some(([name]) => ['dialog', 'secret', 'confirm'].includes(name)), false);
  const item = await f.agent.prepare('config_one', prepareRequest());
  assert.equal((await f.agent.confirm(item.handle)).outcome, 'observed');
  assert.equal(f.calls.filter(([name]) => name === 'secret').length, 1);
  assert.equal(f.calls.find(([name]) => name === 'secret')[1], env);
  assert.ok(f.calls.findIndex(([name]) => name === 'dialog') < f.calls.findIndex(([name]) => name === 'secret'));
  assert.equal(JSON.stringify(item).includes(secret), false);
  await assert.rejects(async () => f.agent.confirm(item.handle), { code: 'GENERATION_RESOLVE_ONLY' });
});

test('lost register reply retains original mutation; resolve null does not permit any automatic repost', async () => {
  const f = fixture();
  f.profiles.register = async (request) => { f.calls.push(['register', structuredClone(request)]); throw new Error(secret); };
  const first = await f.register();
  assert.equal(first.outcome, 'unknown');
  f.profiles.resolveRegister = async () => ({ ...envelope(), receipt: null, record: null });
  assert.equal((await f.agent.resolveMutation(first.handle)).outcome, 'unknown');
  assert.deepEqual(await f.register(), first);
  await assert.rejects(f.register('new_key'), { code: 'GENERATION_PROFILE_OUTCOME_PENDING' });
  assert.equal(f.calls.filter(([name]) => name === 'register').length, 1);
  assert.equal(JSON.stringify(first).includes(secret), false);
  f.profiles.resolveRegister = async (request) => ({ ...envelope(), record: f.current,
    receipt: { ...receipt(), idempotency_key: request.idempotency_key } });
  assert.equal((await f.agent.resolveMutation(first.handle)).outcome, 'observed');
  await f.agent.prepare('config_one', prepareRequest());
});

test('replacement closes old prompt and retains original secretless intent resolution', async () => {
  const f = fixture(), entered = deferred(), prompt = deferred();
  f.options.showMessageBox = async () => { entered.resolve(); return prompt.promise; };
  await f.register();
  const first = await f.agent.prepare('config_one', prepareRequest());
  const confirmation = f.agent.confirm(first.handle);
  await entered.promise;
  f.setCurrent(record({ version: 2 }));
  await f.register('replacement');
  prompt.resolve({ response: 1 });
  await assert.rejects(confirmation, { code: 'GENERATION_CLOSED' });
  assert.equal(f.calls.some(([name]) => name === 'secret'), false);
  assert.equal((await f.agent.resolve(first.handle)).intent.intent_id, first.summary.intent.intent_id);
  await assert.rejects(async () => f.agent.confirm(first.handle), { code: 'GENERATION_CONFIG_UNTRUSTED' });
});

test('same ProviderBinding with replaced model/profile/catalog cannot reach a native prompt', async () => {
  for (const change of [
    (summary) => { summary.profile_sha256 = 'f'.repeat(64); },
    (summary) => { summary.tool_catalog.catalog_digest = 'f'.repeat(64); },
    (summary) => { summary.model_profile.adapter_version = 'another_adapter'; },
    (summary) => { summary.streaming = false; },
  ]) {
    const f = fixture();
    await f.register(); change(f.summary);
    await assert.rejects(f.agent.prepare('config_one', prepareRequest()), { code: 'GENERATION_CONFIG_UNTRUSTED' });
    assert.equal(f.calls.some(([name]) => name === 'dialog'), false);
  }
});

test('registered_only or historical mutation records do not install generation mappings', async () => {
  for (const kind of ['registered_only', 'historical']) {
    const f = fixture();
    if (kind === 'registered_only') f.setMode(kind); else f.setCurrent(record({ status: 'historical' }));
    assert.equal((await f.register()).outcome, 'observed');
    await assert.rejects(f.agent.prepare('config_one', prepareRequest()), { code: 'GENERATION_CONFIG_UNTRUSTED' });
  }
});

test('main reopening verifies full current record and validates environment names without reading them', async () => {
  const f = fixture();
  await assert.rejects(f.agent.selectProfile(f.current, 'KEY=value'), { code: 'GENERATION_CONFIG_INVALID' });
  await f.agent.selectProfile(f.current, env);
  assert.equal(f.calls.some(([name]) => name === 'secret'), false);
  const different = structuredClone(f.current); different.policy.timeout_seconds = 59;
  await assert.rejects(f.agent.selectProfile(different, env), { code: 'GENERATION_CONFIG_UNTRUSTED' });
  await assert.rejects(f.agent.prepare('config_one', prepareRequest()), { code: 'GENERATION_CONFIG_UNTRUSTED' });
});

test('late get cannot restore mapping after replacement, invalidation or close', async () => {
  for (const action of ['replace', 'invalidate', 'close']) {
    const f = fixture(), pending = deferred();
    f.profiles.get = async () => pending.promise;
    const selecting = f.agent.selectProfile(f.current, env);
    if (action === 'replace') await f.register();
    else if (action === 'invalidate') f.agent.invalidate();
    else f.agent.close();
    pending.resolve({ ...envelope(), record: f.current });
    await assert.rejects(selecting, { code: action === 'close' ? 'GENERATION_CLOSED' : 'GENERATION_CONFIG_UNTRUSTED' });
  }
});

test('profile revoke retires binding and original intent remains queryable; explicit conflicts are bounded', async () => {
  const f = fixture();
  await f.register();
  const item = await f.agent.prepare('config_one', prepareRequest());
  assert.equal((await f.agent.revokeProfile(documents().RevokeRequest)).outcome, 'observed');
  await assert.rejects(async () => f.agent.confirm(item.handle), { code: 'GENERATION_CONFIG_UNTRUSTED' });
  assert.equal((await f.agent.resolve(item.handle)).state, 'prepared');
  const g = fixture();
  g.profiles.register = async () => { throw new ProfileHttpError('DESKTOP_PROFILE_IN_USE', 409); };
  const rejected = await g.register();
  assert.equal(rejected.outcome, 'rejected');
  assert.equal((await g.agent.resolveMutation(rejected.handle)).code, 'DESKTOP_PROFILE_IN_USE');
});

test('confirmation identity survives same-key prepare and closing its original broker', async () => {
  const f = fixture();
  await f.register();
  const item = await f.agent.prepare('config_one', prepareRequest());
  const observed = await f.agent.confirm(item.handle);
  await f.agent.prepare('config_one', prepareRequest());
  f.setCurrent(record({ version: 2 })); await f.register('replacement');
  f.generation.resolve = async () => ({ ...observed.status, confirmation_id: 'substituted_confirmation' });
  await assert.rejects(f.agent.resolve(item.handle), { code: 'GENERATION_EVIDENCE_MISMATCH' });
  f.generation.resolve = async () => observed.status;
  assert.equal((await f.agent.resolve(item.handle)).confirmation_id, observed.status.confirmation_id);
});
