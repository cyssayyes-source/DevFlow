import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { createCipheriv, createDecipheriv, randomBytes } from 'node:crypto';
import { chmod, mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { NativeGenerationIpc } from '../dist/electron/main/backend/generationIpc.js';
import { GenerationCredentialReader } from '../dist/electron/main/backend/generationCredentials.js';
import { ProviderCredentialVault } from '../dist/electron/main/providerCredentials.js';
import { NativeDesktopAgent } from '../dist/electron/main/backend/nativeDesktopAgent.js';
import { ProfileHttpError } from '../dist/electron/main/backend/profileClient.js';
import { record, receipt, envelope } from './profile-fixtures.mjs';
import { prepared, runRequest, status, run } from './generation-fixtures.mjs';

const fakeSecret = 'FAKE_ipc_credential';
const workspace = { id: 'workspace_one', name: 'Project', canonical_root: prepared().canonical_root, created_at: '2026-12-07T00:00:00Z' };
const session = { id: 'session_one', workspace_id: workspace.id, title: 'Task', created_at: workspace.created_at,
  archived_at: null, current_run: null };
const proposal = () => ({ requestId: 'register_one', configId: 'config_one', expectedVersion: null,
  providerId: 'openai', endpoint: 'https://provider.example/v1', modelId: 'model_one',
  credential: { kind: 'environment', name: 'TEST_GENERATION_KEY' }, thinking: false, streaming: true });
function deferred() { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; }
function value(reply) { assert.equal(reply.ok, true, JSON.stringify(reply)); return reply.value; }
function refused(reply, code) { assert.deepEqual(reply, { ok: false, code }); }
function fixture(t, credentialReader) {
  const handlers = new Map(), sender = {}, frame = {}, calls = [];
  const event = { sender, senderFrame: frame };
  const state = { document: {}, record: null, summary: null, observed: null, credential: () => fakeSecret };
  function mutation(request, action = 'register') {
    return { ...envelope(), record: structuredClone(state.record), receipt: { ...receipt({ action,
      config_id: state.record.proposal.config_id, version: state.record.profile_version }), idempotency_key: request.idempotency_key } };
  }
  const profiles = { instanceId: 'desktop_instance',
    async register(request) {
      calls.push(['register', structuredClone(request)]);
      const p = request.proposal;
      state.record = record({ config_id: p.config_id, version: (p.expected_version ?? 0) + 1, provider: p.provider_id });
      state.record.proposal = structuredClone(p);
      Object.assign(state.record.provider_binding, { endpoint: p.endpoint, credential_ref: p.credential_ref });
      state.record.model_profile.model_id = p.model_id;
      return mutation(request);
    },
    async resolveRegister(request) { calls.push(['resolveRegister', structuredClone(request)]); return mutation(request); },
    async revoke(request) {
      calls.push(['revokeProfile', structuredClone(request)]);
      state.record = { ...state.record, status: 'revoked', revoked_at: '2026-12-07T00:02:00Z' };
      return mutation(request, 'revoke');
    },
    async resolveRevoke(request) { calls.push(['resolveRevoke', structuredClone(request)]); return mutation(request, 'revoke'); },
    async get() { return { ...envelope(), record: structuredClone(state.record) }; },
  };
  const generation = { instanceId: 'desktop_instance',
    async prepare(request) {
      calls.push(['prepare', structuredClone(request)]);
      const summary = prepared(request.request.model.provider_id);
      summary.intent.confirmation_scope = request.confirmation_scope;
      summary.request = structuredClone(request.request);
      summary.idempotency_key = request.idempotency_key;
      for (const key of ['provider_binding', 'model_profile', 'profile_id', 'profile_version', 'profile_sha256', 'capabilities', 'tool_catalog']) {
        summary[key] = structuredClone(state.record[key]);
      }
      summary.thinking = state.record.proposal.thinking; summary.streaming = state.record.proposal.streaming;
      summary.sources = request.request.source_message_ids.map((id) => ({ id, version: 1, content_hash: 'c'.repeat(64) }));
      summary.status = { ...status(), intent: summary.intent };
      state.summary = summary; state.observed = summary.status;
      return structuredClone(summary);
    },
    async resolve(request) { calls.push(['resolve', structuredClone(request)]); return structuredClone(state.observed); },
    async confirm(request) {
      calls.push(['confirm', structuredClone(request)]);
      state.observed = { ...state.observed, state: 'consumed', run: run(), confirmable: false, authorization: 'active',
        credential_state: 'installed', confirmation_id: request.confirmation_id, worker_state: 'finished', execution: 'started' };
      return structuredClone(state.observed);
    },
    async revoke(request) {
      calls.push(['revokeRun', structuredClone(request)]);
      state.observed = { ...state.observed, state: 'revoked', authorization: 'revoked', confirmable: false };
      return structuredClone(state.observed);
    },
  };
  const connection = {
    async listWorkspaces() { calls.push(['workspaces']); return { items: [workspace], next_cursor: null }; },
    async request(request) { assert.equal(request.operation, 'listSessions'); calls.push(['sessions']);
      return { status: 200, body: { items: [session], next_cursor: null } }; },
  };
  const backend = {
    profilesClient: () => profiles, generationClient: () => generation, workbenchTransport: () => connection,
    createNativeAgent(options) {
      calls.push(['createAgent']);
      return new NativeDesktopAgent(profiles, generation, { ...options,
        readiness: async () => ({ instance_id: generation.instanceId, phase: 'ready', health: 'healthy', compatible: true, admission_open: true }),
        observeRun: async () => { throw new Error('unused'); },
        readCredential: (name) => { calls.push(['credential', name]); return state.credential(); },
        now: () => Date.parse('2026-12-07T00:01:00Z') });
    },
  };
  state.backend = backend;
  const ipc = new NativeGenerationIpc({ handle: (name, handler) => handlers.set(name, handler), removeHandler: (name) => handlers.delete(name) },
    (source) => source.sender === sender && source.senderFrame === frame, () => state.backend, () => state.document, credentialReader);
  t.after(() => ipc.close());
  const invoke = (channel, ...args) => handlers.get(`generation:${channel}`)(event, ...args);
  const select = async () => value(await invoke('select-workspace', { workspaceId: workspace.id, sessionId: session.id }));
  const register = async (changes = {}) => value(await invoke('register-profile', { ...proposal(), ...changes }));
  const prepare = async (changes = {}) => {
    const selected = await select();
    const input = { requestId: 'prepare_one', configId: 'config_one', selectionId: selected.selectionId,
      text: 'Read original source', budget: runRequest().budget, sourceMessageIds: ['message_one'], ...changes };
    return { input, attempt: value(await invoke('prepare-run', input)) };
  };
  return { ipc, handlers, event, invoke, select, register, prepare, calls, state, profiles, generation, connection, backend };
}

test('ten fixed channels reject foreign sender/frame and additional arguments before composition', async (t) => {
  const f = fixture(t);
  assert.equal(f.handlers.size, 10);
  for (const [name, handler] of f.handlers) {
    const args = name.endsWith(':state') ? [] : [{}];
    for (const event of [{ ...f.event, sender: {} }, { ...f.event, senderFrame: {} }]) {
      refused(await handler(event, ...args), 'GENERATION_INVALID_REQUEST');
    }
    refused(await handler(f.event, ...args, {}), 'GENERATION_INVALID_REQUEST');
  }
  assert.deepEqual(f.calls, []);
});

test('registration binds explicit provider/env metadata without reading or presenting credentials', async (t) => {
  for (const providerId of ['openai', 'deepseek']) {
    const f = fixture(t);
    const registration = await f.register({ providerId, endpoint: 'https://PROVIDER.example:443/v1/' });
    assert.equal(registration.outcome, 'observed');
    const request = f.calls.find(([name]) => name === 'register')[1];
    assert.equal(request.proposal.endpoint, 'https://provider.example/v1');
    assert.match(request.proposal.credential_ref, /^[0-9a-f-]{36}$/);
    assert.equal(Object.hasOwn(request, 'credentialEnv'), false);
    const state = value(await f.invoke('state'));
    assert.deepEqual(state.profiles[0].credential, { kind: 'environment', name: 'TEST_GENERATION_KEY' });
    assert.equal(state.profiles[0].record.model_profile.provider_id, providerId);
    assert.equal(f.calls.some(([name]) => ['credential', 'confirm', 'dialog'].includes(name)), false);
  }
});

test('renderer cannot supply secret, root identity, complete profiles, confirmation bodies or arbitrary transport', async (t) => {
  const f = fixture(t);
  for (const [field, added] of Object.entries({ secret: fakeSecret, rootIdentity: 'forged', profile: record(), url: 'https://other.example' })) {
    refused(await f.invoke('register-profile', { ...proposal(), [field]: added }), 'GENERATION_INVALID_REQUEST');
  }
  for (const name of ['NAME=value', '', 'X'.repeat(257)]) {
    refused(await f.invoke('register-profile', { ...proposal(), credential: { kind: 'environment', name } }), 'GENERATION_CONFIG_INVALID');
  }
  assert.equal((await f.invoke('register-profile', { ...proposal(), modelId: 'X'.repeat(20_000) })).ok, false);
  await f.register();
  const { input, attempt } = await f.prepare();
  for (const added of [{ rootIdentity: 'forged' }, { model: runRequest().model }, { instance_id: 'forged' }]) {
    refused(await f.invoke('prepare-run', { ...input, ...added }), 'GENERATION_INVALID_REQUEST');
  }
  refused(await f.invoke('confirm-run', { handle: attempt.handle, secret: fakeSecret }), 'GENERATION_SEND_REQUIRED');
  refused(await f.invoke('confirm-run', attempt.handle), 'GENERATION_SEND_REQUIRED');
  assert.equal(f.calls.filter(([name]) => name === 'register').length, 1);
  assert.equal(f.calls.filter(([name]) => name === 'prepare').length, 1);
  assert.equal(f.calls.some(([name]) => ['credential', 'confirm', 'dialog'].includes(name)), false);
});

test('single Send uses original instance/session/model/scope without a modal or repeated start', async (t) => {
  const f = fixture(t);
  await f.register();
  const { input, attempt } = await f.prepare();
  const request = f.calls.find(([name]) => name === 'prepare')[1];
  assert.equal(request.instance_id, 'desktop_instance');
  assert.equal(request.session_id, session.id);
  assert.equal(request.confirmation_scope, input.selectionId);
  assert.deepEqual(request.request.model, { ...runRequest().model, configuration_ref: input.configId });
  assert.deepEqual(request.request.budget, input.budget);
  assert.deepEqual(value(await f.invoke('prepare-run', input)), attempt);
  assert.equal(f.calls.filter(([name]) => name === 'prepare').length, 1);
  assert.equal(f.calls.some(([name]) => ['credential', 'confirm'].includes(name)), false);
  const sent = value(await f.invoke('send-run', input));
  assert.equal(sent.outcome, 'observed');
  assert.equal(sent.status.execution, 'started');
  assert.deepEqual(value(await f.invoke('send-run', input)), sent);
  assert.equal(f.calls.filter(([name]) => name === 'credential').length, 1);
  assert.equal(f.calls.filter(([name]) => name === 'confirm').length, 1);
  assert.equal(f.calls.filter(([name]) => name === 'prepare').length, 1);
  assert.equal(f.calls.some(([name]) => name === 'dialog'), false);
});

test('lost confirm reply is latched before upload and reload exposes only original secretless resolution', async (t) => {
  const f = fixture(t); await f.register(); const { attempt, input } = await f.prepare();
  const original = f.generation.confirm;
  f.generation.confirm = async (request) => { await original(request); throw new Error(fakeSecret); };
  assert.equal(value(await f.invoke('send-run', input)).outcome, 'unknown');
  assert.equal(value(await f.invoke('send-run', input)).outcome, 'unknown');
  f.state.document = {}; f.ipc.resetRenderer();
  const retained = value(await f.invoke('state'));
  assert.equal(retained.attempts[0].handle, attempt.handle);
  assert.equal(JSON.stringify(retained).includes(fakeSecret), false);
  assert.equal(value(await f.invoke('resolve-run', attempt.handle)).status.run.id, 'run_one');
  assert.equal(f.calls.filter(([name]) => name === 'credential').length, 1);
  assert.equal(f.calls.filter(([name]) => name === 'confirm').length, 1);
  for (const [, request] of f.calls.filter(([name]) => name === 'resolve')) assert.equal(Object.hasOwn(request, 'secret'), false);
});

test('missing credential still latches the handle and never uploads or retries access', async (t) => {
  const f = fixture(t); await f.register(); const { input } = await f.prepare();
  f.state.credential = () => undefined;
  assert.equal(value(await f.invoke('send-run', input)).outcome, 'not_sent');
  assert.equal(value(await f.invoke('send-run', input)).outcome, 'not_sent');
  assert.equal(f.calls.filter(([name]) => name === 'credential').length, 1);
  assert.equal(f.calls.filter(([name]) => name === 'confirm').length, 0);
});

test('selection change during original asynchronous credential read stops upload while IPC is busy', async (t) => {
  const f = fixture(t); await f.register(); const { input, attempt } = await f.prepare();
  const entered = deferred(), credential = deferred();
  f.state.credential = async () => { entered.resolve(); return credential.promise; };
  const pending = f.invoke('send-run', input); await entered.promise;
  refused(await f.invoke('select-workspace', { workspaceId: workspace.id, sessionId: session.id }), 'GENERATION_BUSY');
  credential.resolve(fakeSecret);
  assert.equal(value(await pending).outcome, 'not_sent');
  assert.equal(f.calls.filter(([name]) => name === 'credential').length, 1);
  assert.equal(f.calls.some(([name]) => name === 'confirm'), false);
  await f.select();
  refused(await f.invoke('send-run', input), 'GENERATION_SELECTION_CHANGED');
  assert.equal(value(await f.invoke('resolve-run', attempt.handle)).status.execution, 'not_started');
});

test('navigation during registration suppresses old response and retains its nonsecret receipt', async (t) => {
  const f = fixture(t), entered = deferred(), gate = deferred();
  const original = f.profiles.register;
  f.profiles.register = async (request) => { const result = await original(request); entered.resolve(); await gate.promise; return result; };
  const pending = f.invoke('register-profile', proposal()); await entered.promise;
  f.state.document = {}; f.ipc.resetRenderer(); gate.resolve();
  refused(await pending, 'GENERATION_DOCUMENT_CHANGED');
  const retained = value(await f.invoke('state'));
  assert.equal(retained.mutations[0].outcome, 'observed');
  assert.equal(retained.profiles[0].record.proposal.config_id, 'config_one');
  assert.equal(f.calls.some(([name]) => ['credential', 'confirm'].includes(name)), false);
});

test('replacement backend/client/connection cannot publish a late reply or reuse the old binding', async (t) => {
  for (const change of ['backend', 'generation', 'profiles', 'connection']) {
    const f = fixture(t), entered = deferred(), gate = deferred();
    const original = f.profiles.register;
    f.profiles.register = async (request) => { const result = await original(request); entered.resolve(); await gate.promise; return result; };
    const pending = f.invoke('register-profile', proposal()); await entered.promise;
    if (change === 'backend') f.state.backend = { ...f.backend };
    else if (change === 'generation') f.backend.generationClient = () => ({ ...f.generation });
    else if (change === 'profiles') f.backend.profilesClient = () => ({ ...f.profiles });
    else f.backend.workbenchTransport = () => ({ ...f.connection });
    gate.resolve(); refused(await pending, 'GENERATION_DOCUMENT_CHANGED');
    refused(await f.invoke('state'), 'GENERATION_INSTANCE_CHANGED');
  }
});

test('unknown register resolves with original key/body and never accepts a substitute mutation', async (t) => {
  const f = fixture(t), original = f.profiles.register;
  f.profiles.register = async (request) => { await original(request); throw new Error(fakeSecret); };
  const unknown = await f.register(); assert.equal(unknown.outcome, 'unknown');
  assert.deepEqual(await f.register(), unknown);
  refused(await f.invoke('register-profile', { ...proposal(), modelId: 'different' }), 'GENERATION_REQUEST_CHANGED');
  refused(await f.invoke('register-profile', { ...proposal(), requestId: 'substitute' }), 'GENERATION_PROFILE_RESOLVE_REQUIRED');
  const resolver = f.profiles.resolveRegister;
  f.profiles.resolveRegister = async () => ({ ...envelope(), receipt: null, record: null });
  assert.equal(value(await f.invoke('resolve-profile', unknown.handle)).outcome, 'unknown');
  f.profiles.resolveRegister = resolver;
  assert.equal(value(await f.invoke('resolve-profile', unknown.handle)).outcome, 'observed');
  assert.deepEqual(f.calls.find(([name]) => name === 'resolveRegister')[1], f.calls.find(([name]) => name === 'register')[1]);
  assert.equal(f.calls.filter(([name]) => name === 'register').length, 1);
});

test('resolving an old observed registration cannot reinstate a revoked profile', async (t) => {
  const f = fixture(t), registration = await f.register();
  assert.equal(value(await f.invoke('revoke-profile', { requestId: 'revoke_profile', configId: 'config_one', expectedVersion: 1 })).outcome, 'observed');
  assert.deepEqual(value(await f.invoke('resolve-profile', registration.handle)), registration);
  assert.deepEqual(value(await f.invoke('state')).profiles, []);
});

test('lost profile revoke cannot be replaced and resolves its original version and key', async (t) => {
  const f = fixture(t); await f.register();
  const original = f.profiles.revoke;
  f.profiles.revoke = async (request) => { await original(request); throw new Error(fakeSecret); };
  const request = { requestId: 'revoke_profile', configId: 'config_one', expectedVersion: 1 };
  const unknown = value(await f.invoke('revoke-profile', request));
  assert.equal(unknown.outcome, 'unknown');
  assert.deepEqual(value(await f.invoke('revoke-profile', request)), unknown);
  refused(await f.invoke('revoke-profile', { ...request, expectedVersion: 2 }), 'GENERATION_REQUEST_CHANGED');
  refused(await f.invoke('register-profile', { ...proposal(), requestId: 'replacement' }), 'GENERATION_PROFILE_RESOLVE_REQUIRED');
  assert.equal(value(await f.invoke('resolve-profile', unknown.handle)).outcome, 'observed');
  assert.deepEqual(f.calls.find(([name]) => name === 'resolveRevoke')[1], f.calls.find(([name]) => name === 'revokeProfile')[1]);
  assert.equal(f.calls.filter(([name]) => name === 'revokeProfile').length, 1);
  assert.deepEqual(value(await f.invoke('state')).profiles, []);
});

test('navigation before prepare resolves cannot publish a handle into the next document', async (t) => {
  const f = fixture(t); await f.register(); const selected = await f.select();
  const original = f.generation.prepare, entered = deferred(), gate = deferred();
  f.generation.prepare = async (request) => { const result = await original(request); entered.resolve(); await gate.promise; return result; };
  const input = { requestId: 'prepare_one', configId: 'config_one', selectionId: selected.selectionId,
    text: 'Read', budget: runRequest().budget, sourceMessageIds: [] };
  const pending = f.invoke('prepare-run', input); await entered.promise;
  f.state.document = {}; f.ipc.resetRenderer(); gate.resolve();
  refused(await pending, 'GENERATION_SELECTION_CHANGED');
  assert.deepEqual(value(await f.invoke('state')).attempts, []);
  refused(await f.invoke('prepare-run', input), 'GENERATION_SELECTION_CHANGED');
  assert.equal(f.calls.some(([name]) => ['credential', 'confirm', 'dialog'].includes(name)), false);
});

test('sandboxed preload exposes only fixed generation methods and redacts IPC failures', async () => {
  let bridge, reject = false; const calls = [];
  runInNewContext(readFileSync(new URL('../dist/electron/preload/index.cjs', import.meta.url), 'utf8'), {
    exports: {}, require(name) {
      assert.equal(name, 'electron');
      return { contextBridge: { exposeInMainWorld(name, api) { assert.equal(name, 'devflowDesktop'); bridge = api; } },
        ipcRenderer: { on() {}, removeListener() {}, async invoke(...args) {
          calls.push(args); if (reject) throw new Error(fakeSecret); return { ok: true, value: null };
        } } };
    },
  });
  const methods = { getGenerationState: 'state', selectGenerationWorkspace: 'select-workspace',
    registerGenerationProfile: 'register-profile', revokeGenerationProfile: 'revoke-profile', resolveGenerationProfile: 'resolve-profile',
    prepareGenerationRun: 'prepare-run', sendGenerationRun: 'send-run', confirmGenerationRun: 'confirm-run', resolveGenerationRun: 'resolve-run', revokeGenerationRun: 'revoke-run' };
  assert.equal(Object.isFrozen(bridge), true);
  for (const [method, channel] of Object.entries(methods)) {
    const args = method === 'getGenerationState' ? [] : ['original_handle_or_body'];
    await bridge[method](...args);
    assert.deepEqual(calls.at(-1), [`generation:${channel}`, ...args]);
    reject = true;
    const failed = await bridge[method](...args);
    assert.equal(failed.ok, false); assert.equal(failed.code, 'GENERATION_CHANNEL_UNAVAILABLE');
    assert.equal(JSON.stringify(failed).includes(fakeSecret), false);
    reject = false;
  }
  assert.equal(Object.hasOwn(bridge, 'invoke'), false);
});

test('mutation history reaches a fixed bound without evicting unresolved identities', async (t) => {
  const f = fixture(t);
  f.profiles.register = async (request) => { f.calls.push(['register', request]); throw new ProfileHttpError('DESKTOP_PROFILE_CONFLICT', 409); };
  let first;
  for (let index = 0; index < 256; index++) {
    const result = await f.register({ requestId: `bounded_${index}` });
    assert.equal(result.outcome, 'rejected'); first ??= result;
  }
  refused(await f.invoke('register-profile', { ...proposal(), requestId: 'over_limit' }), 'GENERATION_CAPACITY');
  assert.deepEqual(value(await f.invoke('resolve-profile', first.handle)), first);
  assert.equal(value(await f.invoke('state')).mutations.length, 256);
  assert.equal(f.calls.filter(([name]) => name === 'register').length, 256);
});

test('missing authenticated capabilities stay unavailable; close removes all channels', async (t) => {
  const f = fixture(t);
  f.backend.generationClient = () => undefined;
  refused(await f.invoke('state'), 'GENERATION_UNAVAILABLE');
  assert.deepEqual(f.calls, []);
  const handler = f.handlers.get('generation:state');
  f.ipc.close();
  assert.equal(f.handlers.size, 0);
  refused(await handler(f.event), 'GENERATION_INVALID_REQUEST');
});

async function vaultFixture(t) {
  const directory = await mkdtemp(join(tmpdir(), 'devflow-generation-vault-'));
  await chmod(directory, 0o700);
  t.after(() => rm(directory, { recursive: true, force: true }));
  const key = randomBytes(32); let reads = 0;
  const storage = {
    isEncryptionAvailable: () => true,
    encryptString(value) {
      const iv = randomBytes(12), cipher = createCipheriv('aes-256-gcm', key, iv);
      const ciphertext = Buffer.concat([cipher.update(value, 'utf8'), cipher.final()]);
      return Buffer.concat([iv, cipher.getAuthTag(), ciphertext]);
    },
    decryptString(bytes) {
      reads++;
      const cipher = createDecipheriv('aes-256-gcm', key, bytes.subarray(0, 12));
      cipher.setAuthTag(bytes.subarray(12, 28));
      return Buffer.concat([cipher.update(bytes.subarray(28)), cipher.final()]).toString('utf8');
    },
  };
  const vault = new ProviderCredentialVault(directory, storage);
  const saved = await vault.save({ protocol: 'openai-compatible', baseUrl: proposal().endpoint, apiKey: fakeSecret });
  assert.equal(saved.ok, true);
  const credential = { kind: 'vault', reference: saved.credentialRef, protocol: 'openai-compatible', baseUrl: proposal().endpoint };
  const f = fixture(t, new GenerationCredentialReader(new ProviderCredentialVault(directory, storage), () => {
    assert.fail('vault must not fall back to environment');
  }));
  return { ...f, vault, credential, directory, get reads() { return reads; } };
}

test('existing encrypted API Key survives vault recreation and is decrypted only by original Send', async (t) => {
  const f = await vaultFixture(t);
  const encrypted = await readFile(join(f.directory, `${f.credential.reference}.bin`));
  assert.equal(encrypted.includes(Buffer.from(fakeSecret)), false);
  const registration = await f.register({ credential: f.credential });
  const { input } = await f.prepare();
  assert.equal(f.reads, 0);
  const request = f.calls.find(([name]) => name === 'register')[1];
  assert.notEqual(request.proposal.credential_ref, f.credential.reference);
  assert.equal(JSON.stringify(request).includes(fakeSecret), false);
  const sent = value(await f.invoke('send-run', input));
  assert.equal(sent.outcome, 'observed');
  assert.equal(f.reads, 1);
  assert.equal(f.calls.find(([name]) => name === 'confirm')[1].secret, fakeSecret);
  assert.deepEqual(value(await f.invoke('send-run', input)), sent);
  await f.invoke('resolve-run', sent.handle); await f.invoke('resolve-profile', registration.handle);
  assert.equal(f.reads, 1);
  const retained = value(await f.invoke('state'));
  assert.deepEqual(retained.profiles[0].credential, f.credential);
  assert.equal(JSON.stringify(retained).includes(fakeSecret), false);
});

test('vault target mismatch refuses registration before reading or mutating; corrected same key remains usable', async (t) => {
  const f = await vaultFixture(t);
  for (const changed of [{ protocol: 'anthropic' }, { protocol: 'gemini' }, { baseUrl: 'https://other.example/v1' }]) {
    refused(await f.invoke('register-profile', { ...proposal(), credential: { ...f.credential, ...changed } }), 'GENERATION_CONFIG_INVALID');
  }
  assert.equal(f.reads, 0);
  assert.equal(f.calls.some(([name]) => name === 'register'), false);
  assert.equal((await f.register({ credential: f.credential })).outcome, 'observed');
});

test('a forged endpoint on a saved reference cannot transfer the stored key to another target', async (t) => {
  const f = await vaultFixture(t), endpoint = 'https://other.example/v1';
  await f.register({ endpoint, credential: { ...f.credential, baseUrl: endpoint } });
  const { input } = await f.prepare();
  const sent = value(await f.invoke('send-run', input));
  assert.equal(sent.outcome, 'not_sent');
  assert.equal(f.calls.some(([name]) => name === 'confirm'), false);
  assert.equal(f.reads, 1);
  assert.deepEqual(value(await f.invoke('send-run', input)), sent);
  assert.equal(f.reads, 1);
});

test('deleted API Key fails once without falling back to environment or returning secret diagnostics', async (t) => {
  const f = await vaultFixture(t);
  await f.register({ credential: f.credential }); const { input } = await f.prepare();
  await f.vault.remove(f.credential.reference);
  const sent = value(await f.invoke('send-run', input));
  assert.equal(sent.outcome, 'not_sent');
  assert.equal(f.reads, 0);
  assert.equal(f.calls.some(([name]) => name === 'confirm'), false);
  assert.equal(JSON.stringify(sent).includes(fakeSecret), false);
});

test('unknown API Key registration and lost start reply retain original reference without rereading', async (t) => {
  const f = await vaultFixture(t), register = f.profiles.register, confirm = f.generation.confirm;
  f.profiles.register = async (request) => { await register(request); throw new Error('reply lost'); };
  const original = await f.register({ credential: f.credential });
  assert.equal(original.outcome, 'unknown'); assert.equal(f.reads, 0);
  assert.equal(value(await f.invoke('resolve-profile', original.handle)).outcome, 'observed');
  const { input, attempt } = await f.prepare();
  f.generation.confirm = async (request) => { await confirm(request); throw new Error(fakeSecret); };
  assert.equal(value(await f.invoke('send-run', input)).outcome, 'unknown');
  assert.equal(value(await f.invoke('send-run', input)).outcome, 'unknown');
  f.state.document = {}; f.ipc.resetRenderer();
  assert.equal(value(await f.invoke('resolve-run', attempt.handle)).status.execution, 'started');
  assert.equal(f.reads, 1);
  assert.equal(f.calls.filter(([name]) => name === 'confirm').length, 1);
});
