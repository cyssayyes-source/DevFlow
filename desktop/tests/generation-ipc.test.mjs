import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { createCipheriv, createDecipheriv, randomBytes } from 'node:crypto';
import { chmod, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { NativeGenerationIpc } from '../dist/electron/main/backend/generationIpc.js';
import { GenerationCredentialReader } from '../dist/electron/main/backend/generationCredentials.js';
import { GenerationProfileJournal } from '../dist/electron/main/backend/generationProfileJournal.js';
import { GenerationAttemptJournal } from '../dist/electron/main/backend/generationAttemptJournal.js';
import { ProviderCredentialVault } from '../dist/electron/main/providerCredentials.js';
import { NativeDesktopAgent } from '../dist/electron/main/backend/nativeDesktopAgent.js';
import { GenerationConfigurationModel, selectedGenerationModel } from '../src/renderer/features/workbench/generationConfigurationModel.ts';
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
function fixture(t, credentialReader, profileJournal, instanceId = 'desktop_instance', attemptJournal) {
  const handlers = new Map(), sender = {}, frame = {}, calls = [];
  const event = { sender, senderFrame: frame };
  const state = { document: {}, record: null, summary: null, observed: null, credential: () => fakeSecret,
    health: 'healthy', now: Date.parse('2026-12-07T00:01:00Z') };
  function mutation(request, action = 'register') {
    return { ...envelope(), instance_id: instanceId, record: structuredClone(state.record), receipt: { ...receipt({ action,
      config_id: state.record.proposal.config_id, version: state.record.profile_version }), idempotency_key: request.idempotency_key,
      completed_at: action === 'register' ? state.record.created_at : state.record.revoked_at } };
  }
  const profiles = { instanceId,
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
    async get(request) { calls.push(['get', structuredClone(request)]); return { ...envelope(), instance_id: instanceId, record: structuredClone(state.record) }; },
  };
  const generation = { instanceId,
    async prepare(request) {
      calls.push(['prepare', structuredClone(request)]);
      const summary = prepared(request.request.model.provider_id);
      summary.instance_id = instanceId;
      summary.intent.confirmation_scope = request.confirmation_scope;
      summary.request = structuredClone(request.request);
      summary.idempotency_key = request.idempotency_key;
      for (const key of ['provider_binding', 'model_profile', 'profile_id', 'profile_version', 'profile_sha256', 'capabilities', 'tool_catalog']) {
        summary[key] = structuredClone(state.record[key]);
      }
      summary.thinking = state.record.proposal.thinking; summary.streaming = state.record.proposal.streaming;
      summary.sources = request.request.source_message_ids.map((id) => ({ id, version: 1, content_hash: 'c'.repeat(64) }));
      summary.status = { ...status(), instance_id: instanceId, intent: summary.intent };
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
        readiness: async () => ({ instance_id: generation.instanceId, phase: 'ready', health: state.health, compatible: true, admission_open: true }),
        observeRun: async () => { throw new Error('unused'); },
        readCredential: (name) => { calls.push(['credential', name]); return state.credential(); },
        now: () => state.now });
    },
  };
  state.backend = backend;
  const ipc = new NativeGenerationIpc({ handle: (name, handler) => handlers.set(name, handler), removeHandler: (name) => handlers.delete(name) },
    (source) => source.sender === sender && source.senderFrame === frame, () => state.backend, () => state.document,
    credentialReader, profileJournal, attemptJournal);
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

test('twelve fixed channels reject foreign sender/frame and additional arguments before composition', async (t) => {
  const f = fixture(t);
  assert.equal(f.handlers.size, 12);
  for (const [name, handler] of f.handlers) {
    const args = name.endsWith(':state') || name.endsWith(':invalidate-selection') ? [] : [{}];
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
  const pendingAttempt = value(await f.invoke('state')).attempts[0];
  assert.equal(pendingAttempt.requestId, input.requestId);
  assert.equal(pendingAttempt.outcome, 'unknown');
  assert.equal(pendingAttempt.status, null);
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
  const methods = { getGenerationState: 'state', invalidateGenerationSelection: 'invalidate-selection', inspectGenerationProfile: 'inspect-profile', selectGenerationWorkspace: 'select-workspace',
    registerGenerationProfile: 'register-profile', revokeGenerationProfile: 'revoke-profile', resolveGenerationProfile: 'resolve-profile',
    prepareGenerationRun: 'prepare-run', sendGenerationRun: 'send-run', confirmGenerationRun: 'confirm-run', resolveGenerationRun: 'resolve-run', revokeGenerationRun: 'revoke-run' };
  assert.equal(Object.isFrozen(bridge), true);
  for (const [method, channel] of Object.entries(methods)) {
    const args = ['getGenerationState', 'invalidateGenerationSelection'].includes(method) ? [] : ['original_handle_or_body'];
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

async function journalFixture(t) {
  const directory = await mkdtemp(join(tmpdir(), 'devflow-profile-journal-'));
  await chmod(directory, 0o700);
  t.after(() => rm(directory, { recursive: true, force: true }));
  const key = randomBytes(32);
  const storage = {
    isEncryptionAvailable: () => true,
    encryptString(value) {
      const iv = randomBytes(12), cipher = createCipheriv('aes-256-gcm', key, iv);
      const encrypted = Buffer.concat([cipher.update(value, 'utf8'), cipher.final()]);
      return Buffer.concat([iv, cipher.getAuthTag(), encrypted]);
    },
    decryptString(value) {
      const decipher = createDecipheriv('aes-256-gcm', key, value.subarray(0, 12));
      decipher.setAuthTag(value.subarray(12, 28));
      return Buffer.concat([decipher.update(value.subarray(28)), decipher.final()]).toString('utf8');
    },
  };
  return { directory, storage, reopen: () => new GenerationProfileJournal(directory, storage) };
}

test('profile registration is durable before HTTP and exact mapping reopens under a new handshake without repost', async (t) => {
  const j = await journalFixture(t), f = fixture(t, undefined, j.reopen()), register = f.profiles.register;
  f.profiles.register = async (request) => {
    const entries = await j.reopen().load();
    assert.equal(entries.length, 1); assert.equal(entries[0].result, null);
    assert.deepEqual(entries[0].mutation.request, request);
    return register(request);
  };
  const original = await f.register(); f.ipc.close();
  const disk = await readFile(join(j.directory, 'profiles.bin'));
  assert.equal(disk.includes(Buffer.from('TEST_GENERATION_KEY')), false);
  const next = fixture(t, undefined, j.reopen(), 'restarted_instance'); next.state.record = structuredClone(f.state.record);
  const restored = value(await next.invoke('state'));
  assert.deepEqual(restored.mutations, [original]); assert.equal(restored.profiles.length, 1);
  assert.deepEqual(await next.register(), original);
  assert.equal(next.calls.some(([name]) => ['register', 'credential', 'get', 'prepare'].includes(name)), false);
  const { input } = await next.prepare();
  assert.equal(next.calls.filter(([name]) => name === 'get').length, 1);
  assert.equal(next.calls.find(([name]) => name === 'get')[1].instance_id, 'restarted_instance');
  assert.equal(value(await next.invoke('send-run', input)).outcome, 'observed');
  assert.equal(next.calls.filter(([name]) => name === 'credential').length, 1);
  assert.equal(next.calls.some(([name]) => name === 'register'), false);
});

test('lost registration resolves its original proposal/key after restart and never adopts a replacement', async (t) => {
  const j = await journalFixture(t), f = fixture(t, undefined, j.reopen()), register = f.profiles.register;
  f.profiles.register = async (request) => { await register(request); throw new Error('lost'); };
  const original = await f.register(); assert.equal(original.outcome, 'unknown'); f.ipc.close();
  const next = fixture(t, undefined, j.reopen(), 'new_instance'); next.state.record = structuredClone(f.state.record);
  assert.deepEqual(await next.register(), original);
  refused(await next.invoke('register-profile', { ...proposal(), requestId: 'replacement' }), 'GENERATION_PROFILE_RESOLVE_REQUIRED');
  assert.equal(value(await next.invoke('resolve-profile', original.handle)).outcome, 'observed');
  const resolved = next.calls.find(([name]) => name === 'resolveRegister')[1];
  assert.deepEqual(resolved, { ...f.calls.find(([name]) => name === 'register')[1], instance_id: 'new_instance' });
  assert.equal(next.calls.some(([name]) => ['register', 'credential', 'confirm'].includes(name)), false);
});

test('write failure before dispatch makes zero HTTP mutations and restart retains only original resolve', async (t) => {
  const j = await journalFixture(t), store = j.reopen();
  const f = fixture(t, undefined, { load: () => store.load(), save: async (entries) => {
    await store.save(entries); throw new Error('simulated lost local write acknowledgement');
  } });
  refused(await f.invoke('register-profile', proposal()), 'GENERATION_PROFILE_STORAGE_FAILED');
  assert.equal(f.calls.some(([name]) => name === 'register'), false); f.ipc.close();
  const next = fixture(t, undefined, j.reopen());
  const restored = value(await next.invoke('state')); assert.equal(restored.mutations[0].outcome, 'unknown');
  assert.equal((await next.register()).outcome, 'unknown');
  next.profiles.resolveRegister = async (request) => { next.calls.push(['resolveRegister', request]); return { ...envelope(), receipt: null, record: null }; };
  assert.equal(value(await next.invoke('resolve-profile', restored.mutations[0].handle)).outcome, 'unknown');
  assert.equal(next.calls.some(([name]) => ['register', 'credential'].includes(name)), false);
});

test('lost local result write cannot enable Send and reopened pending record resolves without a second POST', async (t) => {
  const j = await journalFixture(t), store = j.reopen(); let saves = 0;
  const f = fixture(t, undefined, { load: () => store.load(), save: async (entries) => {
    if (++saves === 2) throw new Error('disk failed'); await store.save(entries);
  } });
  refused(await f.invoke('register-profile', proposal()), 'GENERATION_PROFILE_STORAGE_FAILED');
  refused(await f.invoke('register-profile', { ...proposal(), requestId: 'new_key' }), 'GENERATION_PROFILE_RESOLVE_REQUIRED');
  const retained = value(await f.invoke('state')).mutations[0];
  assert.equal(retained.outcome, 'unknown'); assert.equal(retained.code, 'GENERATION_PROFILE_STORAGE_FAILED');
  assert.equal(f.calls.filter(([name]) => name === 'register').length, 1); f.ipc.close();
  const next = fixture(t, undefined, j.reopen()); next.state.record = structuredClone(f.state.record);
  const original = value(await next.invoke('state')).mutations[0];
  assert.equal(original.handle, retained.handle);
  assert.equal(value(await next.invoke('resolve-profile', original.handle)).outcome, 'observed');
  assert.equal(next.calls.some(([name]) => ['register', 'credential'].includes(name)), false);
});

test('reopened historical/revoked or changed profiles cannot provide a generation binding', async (t) => {
  for (const changed of ['revoked', 'model']) {
    const j = await journalFixture(t), f = fixture(t, undefined, j.reopen()); await f.register(); f.ipc.close();
    const next = fixture(t, undefined, j.reopen()); next.state.record = structuredClone(f.state.record);
    if (changed === 'revoked') Object.assign(next.state.record, { status: 'revoked', revoked_at: '2026-12-07T00:02:00Z' });
    else { next.state.record.proposal.model_id = 'another'; next.state.record.model_profile.model_id = 'another'; }
    const selected = await next.select();
    refused(await next.invoke('send-run', { requestId: 'prepare_one', configId: 'config_one', selectionId: selected.selectionId,
      text: 'Read', budget: runRequest().budget, sourceMessageIds: [] }), 'GENERATION_CONFIG_UNTRUSTED');
    assert.equal(next.calls.some(([name]) => ['credential', 'prepare', 'confirm', 'register'].includes(name)), false);
  }
});

test('unknown revoke after restart suppresses old profile and cannot be undone by old registration resolution', async (t) => {
  const j = await journalFixture(t), f = fixture(t, undefined, j.reopen()); const registration = await f.register();
  const revoke = f.profiles.revoke;
  f.profiles.revoke = async (request) => { await revoke(request); throw new Error('lost'); };
  const pending = value(await f.invoke('revoke-profile', { requestId: 'revoke_one', configId: 'config_one', expectedVersion: 1 }));
  f.ipc.close();
  const next = fixture(t, undefined, j.reopen()); next.state.record = structuredClone(f.state.record);
  assert.deepEqual(value(await next.invoke('state')).profiles, []);
  assert.deepEqual(value(await next.invoke('resolve-profile', registration.handle)), registration);
  assert.deepEqual(value(await next.invoke('state')).profiles, []);
  assert.equal(value(await next.invoke('resolve-profile', pending.handle)).outcome, 'observed');
  assert.deepEqual(value(await next.invoke('state')).profiles, []);
  assert.equal(next.calls.some(([name]) => ['register', 'revokeProfile', 'credential'].includes(name)), false);
});

test('corrupt, extra-secret and oversized journals refuse before backend or credential access', async (t) => {
  const j = await journalFixture(t), f = fixture(t, undefined, j.reopen()); await f.register(); f.ipc.close();
  const original = await j.reopen().load();
  const documents = [Buffer.from('corrupt'), Buffer.alloc(8 * 1024 * 1024 + 65_537),
    j.storage.encryptString(JSON.stringify({ version: 1, entries: original, secret: fakeSecret })),
    j.storage.encryptString(JSON.stringify({ version: 1, entries: [{ ...original[0], mutation: { ...original[0].mutation, secret: fakeSecret } }] }))];
  for (const bytes of documents) {
    await writeFile(join(j.directory, 'profiles.bin'), bytes, { mode: 0o600 });
    const next = fixture(t, undefined, j.reopen());
    refused(await next.invoke('register-profile', proposal()), 'GENERATION_PROFILE_STORAGE_FAILED');
    assert.equal(next.calls.some(([name]) => ['register', 'get', 'credential'].includes(name)), false); next.ipc.close();
    assert.deepEqual(await readFile(join(j.directory, 'profiles.bin')), bytes);
  }
});

test('navigation or close during journal loading refuses a late registration before any backend mutation', async (t) => {
  for (const action of ['navigate', 'close']) {
    const j = await journalFixture(t), entered = deferred(), gate = deferred(), store = j.reopen();
    const f = fixture(t, undefined, { async load() { entered.resolve(); await gate.promise; return store.load(); },
      save: (entries) => store.save(entries) });
    const pending = f.invoke('register-profile', proposal()); await entered.promise;
    if (action === 'close') f.ipc.close();
    else { f.state.document = {}; f.ipc.resetRenderer(); }
    gate.resolve();
    refused(await pending, action === 'close' ? 'GENERATION_CLOSED' : 'GENERATION_DOCUMENT_CHANGED');
    assert.equal(f.calls.some(([name]) => ['register', 'credential', 'confirm'].includes(name)), false);
    assert.deepEqual(await store.load(), []);
  }
});

async function attemptsFixture(t) {
  const j = await journalFixture(t);
  const attempts = () => new GenerationAttemptJournal(j.directory, j.storage);
  const next = (instance = 'desktop_instance', store = attempts()) => fixture(t, undefined, j.reopen(), instance, store);
  return { ...j, attempts, next };
}

test('Send identity and confirmation are durable before credential access; restart only resolves the original intent', async (t) => {
  const j = await attemptsFixture(t), f = j.next(); await f.register();
  const { input, attempt } = await f.prepare();
  f.state.credential = async () => {
    const [original] = await j.attempts().load();
    assert.equal(original.view.handle, attempt.handle); assert.equal(original.sendAttempted, true);
    assert.match(original.confirmationId, /^[a-f0-9-]{36}$/);
    assert.deepEqual(original.view.status.intent, f.state.summary.intent);
    return fakeSecret;
  };
  const confirm = f.generation.confirm;
  f.generation.confirm = async (request) => { await confirm(request); throw new Error('lost reply'); };
  assert.equal(value(await f.invoke('send-run', input)).outcome, 'unknown'); f.ipc.close();
  const serialized = JSON.stringify(await j.attempts().load());
  assert.equal(serialized.includes(fakeSecret), false); assert.equal(serialized.includes(input.text), false);
  assert.equal(serialized.includes(proposal().credential.name), false);
  const disk = await readFile(join(j.directory, 'attempts.bin'));
  assert.equal(disk.includes(Buffer.from(attempt.handle)), false);
  const next = j.next('restarted_instance'); next.state.observed = { ...f.state.observed, instance_id: 'restarted_instance' };
  const history = value(await next.invoke('state')).attempts;
  assert.equal(history[0].handle, attempt.handle); assert.equal(history[0].outcome, 'unknown');
  assert.deepEqual(value(await next.invoke('send-run', input)), history[0]);
  assert.deepEqual(value(await next.invoke('prepare-run', input)), history[0]);
  refused(await next.invoke('send-run', { ...input, text: 'replacement' }), 'GENERATION_REQUEST_CHANGED');
  refused(await next.invoke('revoke-run', { handle: attempt.handle, requestId: 'new_revoke' }), 'GENERATION_RESOLVE_ONLY');
  const resolved = value(await next.invoke('resolve-run', attempt.handle));
  assert.equal(resolved.outcome, 'observed'); assert.equal(resolved.status.execution, 'started');
  assert.deepEqual(next.calls.find(([name]) => name === 'resolve')[1], {
    instance_id: 'restarted_instance', intent: f.state.summary.intent,
  });
  assert.equal(next.calls.some(([name]) => ['get', 'prepare', 'credential', 'confirm', 'revokeRun', 'register'].includes(name)), false);
  assert.deepEqual((await j.attempts().load())[0].view, resolved);
});

test('prepared-only restart never restores Send authority even when the original backend still reports confirmable', async (t) => {
  const j = await attemptsFixture(t), f = j.next(); await f.register(); const { input, attempt } = await f.prepare(); f.ipc.close();
  const next = j.next(); next.state.observed = f.state.observed;
  assert.equal(value(await next.invoke('send-run', input)).outcome, 'unknown');
  assert.equal(value(await next.invoke('resolve-run', attempt.handle)).status.confirmable, true);
  assert.equal(value(await next.invoke('send-run', input)).outcome, 'observed');
  assert.equal(next.calls.some(([name]) => ['prepare', 'credential', 'confirm'].includes(name)), false);
});

test('lost prepare reply retains the original local handle and key without a substitute prepare after restart', async (t) => {
  const j = await attemptsFixture(t), f = j.next(); await f.register(); const selected = await f.select();
  const input = { requestId: 'lost_prepare', configId: 'config_one', selectionId: selected.selectionId,
    text: 'Read', budget: runRequest().budget, sourceMessageIds: [] };
  const prepare = f.generation.prepare;
  f.generation.prepare = async (request) => {
    const [entry] = await j.attempts().load();
    assert.equal(entry.view.requestId, input.requestId); assert.equal(entry.view.status, null);
    await prepare(request); throw new Error('lost prepare');
  };
  refused(await f.invoke('send-run', input), 'GENERATION_REQUEST_FAILED');
  const original = value(await f.invoke('state')).attempts[0]; f.ipc.close();
  const next = j.next('restarted_instance');
  assert.deepEqual(value(await next.invoke('state')).attempts, [original]);
  assert.deepEqual(value(await next.invoke('send-run', input)), original);
  refused(await next.invoke('resolve-run', original.handle), 'GENERATION_PREPARE_UNRESOLVED');
  assert.equal(next.calls.some(([name]) => ['prepare', 'resolve', 'credential', 'confirm'].includes(name)), false);
});

test('lost local persistence acknowledgements block each subsequent send phase and retain exact recovery evidence', async (t) => {
  for (const phase of ['pending', 'prepared', 'confirmation', 'result']) {
    const j = await attemptsFixture(t), store = j.attempts(); let failed = false;
    const wrapper = { load: () => store.load(), async save(entries) {
      await store.save(entries);
      const entry = entries[0];
      const hit = phase === 'pending' ? entry.view.status === null
        : phase === 'prepared' ? entry.view.status !== null && entry.confirmationId === null
        : phase === 'confirmation' ? entry.confirmationId !== null && entry.view.outcome === 'prepared'
        : entry.view.outcome === 'observed';
      if (hit) { failed = true; throw new Error('lost local acknowledgement'); }
    } };
    const f = j.next('desktop_instance', wrapper); await f.register(); const selected = await f.select();
    const input = { requestId: `send_${phase}`, configId: 'config_one', selectionId: selected.selectionId,
      text: 'Read', budget: runRequest().budget, sourceMessageIds: [] };
    refused(await f.invoke('send-run', input), 'GENERATION_ATTEMPT_STORAGE_FAILED'); assert.equal(failed, true);
    const allowed = phase === 'result' ? 1 : 0;
    assert.equal(f.calls.filter(([name]) => name === 'credential').length, allowed);
    assert.equal(f.calls.filter(([name]) => name === 'confirm').length, allowed);
    f.ipc.close(); const next = j.next('new_instance');
    const original = value(await next.invoke('state')).attempts[0];
    assert.equal(original.requestId, input.requestId);
    assert.deepEqual(value(await next.invoke('send-run', input)), original);
    assert.equal(next.calls.some(([name]) => ['prepare', 'credential', 'confirm'].includes(name)), false);
  }
});

test('selection, document, close, health and expiry changes at the durable barrier prevent even reading the key', async (t) => {
  for (const action of ['selection', 'document', 'close', 'health', 'expiry']) {
    const j = await attemptsFixture(t), store = j.attempts(), entered = deferred(), gate = deferred();
    const f = j.next('desktop_instance', { load: () => store.load(), async save(entries) {
      await store.save(entries);
      if (entries[0].confirmationId && entries[0].view.outcome === 'prepared') { entered.resolve(); await gate.promise; }
    } });
    await f.register(); const { input } = await f.prepare();
    const pending = f.invoke('send-run', input); await entered.promise;
    if (action === 'selection') refused(await f.invoke('select-workspace', { workspaceId: workspace.id, sessionId: session.id }), 'GENERATION_BUSY');
    if (action === 'document') { f.state.document = {}; f.ipc.resetRenderer(); }
    if (action === 'close') f.ipc.close();
    if (action === 'health') f.state.health = 'unhealthy';
    if (action === 'expiry') f.state.now = Date.parse('2026-12-08T00:01:00Z');
    gate.resolve(); const result = await pending;
    if (['document', 'close'].includes(action)) refused(result, 'GENERATION_DOCUMENT_CHANGED');
    else assert.equal(value(result).outcome, 'not_sent');
    assert.equal(f.calls.some(([name]) => ['credential', 'confirm'].includes(name)), false);
  }
});

test('closing during attempt restoration never installs a late request or reads a credential', async (t) => {
  const j = await attemptsFixture(t), store = j.attempts(), entered = deferred(), gate = deferred();
  const f = j.next('desktop_instance', { async load() { entered.resolve(); await gate.promise; return store.load(); },
    save: (entries) => store.save(entries) });
  const pending = f.invoke('state'); await entered.promise; f.ipc.close(); gate.resolve();
  refused(await pending, 'GENERATION_DOCUMENT_CHANGED');
  assert.equal(f.calls.some(([name]) => ['get', 'prepare', 'credential', 'confirm'].includes(name)), false);
  assert.deepEqual(await store.load(), []);
});

test('restored resolution rejects different confirmation, intent, outer instance or Run ownership without replacing stored evidence', async (t) => {
  const j = await attemptsFixture(t), f = j.next(); await f.register(); const { input } = await f.prepare();
  const original = value(await f.invoke('send-run', input)); f.ipc.close();
  const next = j.next('new_instance');
  const mutations = [
    (s) => { s.confirmation_id = '99999999-9999-4999-8999-999999999999'; },
    (s) => { s.intent.intent_id = 'another_intent'; },
    (s) => { s.instance_id = 'other_instance'; },
    (s) => { s.run.session_id = 'another_session'; },
    (s) => { s.run.workspace_id = 'another_workspace'; },
    (s) => { s.run.id = 'another_run'; },
    (s) => { s.run.version += 1; },
  ];
  const before = await j.attempts().load();
  for (const change of mutations) {
    next.state.observed = structuredClone({ ...f.state.observed, instance_id: 'new_instance' }); change(next.state.observed);
    refused(await next.invoke('resolve-run', original.handle), 'GENERATION_EVIDENCE_MISMATCH');
    assert.deepEqual(await j.attempts().load(), before);
  }
});

test('corrupt or structurally substituted attempt journals cannot authorize dispatch or overwrite the original file', async (t) => {
  const j = await attemptsFixture(t), f = j.next(); await f.register(); const { input } = await f.prepare();
  await f.invoke('send-run', input); f.ipc.close();
  const [entry] = await j.attempts().load();
  const altered = structuredClone(entry); altered.view.status.run.session_id = 'another_session';
  const documents = [Buffer.from('corrupt'), Buffer.alloc(8 * 1024 * 1024 + 65_537),
    j.storage.encryptString(JSON.stringify({ version: 1, entries: [{ ...entry, secret: fakeSecret }] })),
    j.storage.encryptString(JSON.stringify({ version: 1, entries: [altered] })),
    j.storage.encryptString(JSON.stringify({ version: 1, entries: [entry, entry] })),
    j.storage.encryptString('{"version":1,"version":1,"entries":[]}')];
  for (const bytes of documents) {
    await writeFile(join(j.directory, 'attempts.bin'), bytes, { mode: 0o600 });
    const next = j.next(); refused(await next.invoke('send-run', input), 'GENERATION_ATTEMPT_STORAGE_FAILED');
    assert.equal(next.calls.some(([name]) => ['get', 'prepare', 'resolve', 'credential', 'confirm'].includes(name)), false);
    assert.deepEqual(await readFile(join(j.directory, 'attempts.bin')), bytes); next.ipc.close();
  }
});

function modelSettings(changes = {}) {
  return { selectedProviderId: 'settings_provider', modelName: 'model_one', providers: [{ id: 'settings_provider', name: 'My provider',
    protocol: 'openai-compatible', providerType: 'openai', baseUrl: 'https://PROVIDER.example:443/v1/',
    credentialEnv: 'TEST_GENERATION_KEY', models: ['model_one', 'second_model'], enabled: true, ...changes }] };
}
const modelOptions = { thinking: false, streaming: true };
function modelBridge(f) {
  return { getGenerationState: () => f.invoke('state'), inspectGenerationProfile: (request) => f.invoke('inspect-profile', request),
    registerGenerationProfile: (request) => f.invoke('register-profile', request), resolveGenerationProfile: (handle) => f.invoke('resolve-profile', handle) };
}
function modelFixture(f) {
  let keys = 0;
  const model = new GenerationConfigurationModel(modelBridge(f), () => `model_request_${++keys}`);
  model.select(selectedGenerationModel(modelSettings(), modelOptions), true);
  return model;
}

test('selected settings use explicit runtime family and original vault metadata without URL or brand inference', () => {
  const reference = '11111111-1111-4111-8111-111111111111';
  const selected = selectedGenerationModel(modelSettings({ credentialEnv: '', credentialRef: reference, apiKey: fakeSecret }), modelOptions);
  assert.deepEqual(selected.credential, { kind: 'vault', reference, protocol: 'openai-compatible', baseUrl: modelSettings().providers[0].baseUrl });
  assert.equal(JSON.stringify(selected).includes(fakeSecret), false);
  for (const providerType of ['kimi', 'glm', 'gemini', 'qwen', 'anthropic', 'siliconflow', 'groq', 'mistral', 'xai', 'openai-compatible', undefined]) {
    assert.throws(() => selectedGenerationModel(modelSettings({ providerType, baseUrl: 'https://api.openai.com/v1' }), modelOptions), /GENERATION_PROVIDER_UNSUPPORTED/);
  }
  assert.throws(() => selectedGenerationModel(modelSettings({ credentialRef: reference }), modelOptions), /GENERATION_CREDENTIAL_SOURCE_REQUIRED/);
  assert.throws(() => selectedGenerationModel(modelSettings({ enabled: false }), modelOptions), /GENERATION_MODEL_NOT_SELECTED/);
  assert.throws(() => selectedGenerationModel({ ...modelSettings(), modelName: 'unlisted' }, modelOptions), /GENERATION_MODEL_NOT_SELECTED/);
  assert.throws(() => selectedGenerationModel(modelSettings(), { streaming: true }), /GENERATION_MODEL_OPTIONS_REQUIRED/);
});

test('profile inspection owns a stable provider/model config identity and reads current head without a key or mutation', async (t) => {
  const f = fixture(t), input = selectedGenerationModel(modelSettings(), modelOptions);
  const first = value(await f.invoke('inspect-profile', input));
  assert.equal(first.current, null); assert.match(first.proposal.configId, /^desktop_[a-f0-9]{64}$/);
  assert.equal(first.proposal.endpoint, 'https://provider.example/v1');
  assert.equal(value(await f.invoke('inspect-profile', { ...input, endpoint: 'https://other.example', credential: { kind: 'environment', name: 'OTHER_KEY' } })).proposal.configId, first.proposal.configId);
  for (const changes of [{ providerConfigId: 'other_settings' }, { modelId: 'second_model' }]) {
    assert.notEqual(value(await f.invoke('inspect-profile', { ...input, ...changes })).proposal.configId, first.proposal.configId);
  }
  for (const changes of [{ secret: fakeSecret }, { configId: 'renderer_identity' }, { expectedVersion: 1 }]) {
    refused(await f.invoke('inspect-profile', { ...input, ...changes }), 'GENERATION_INVALID_REQUEST');
  }
  f.state.record = record();
  refused(await f.invoke('inspect-profile', input), 'GENERATION_EVIDENCE_MISMATCH');
  assert.equal(f.calls.some(([name]) => ['register', 'credential', 'prepare', 'confirm'].includes(name)), false);
});

test('settings controller uses original main inspection/CAS then reuses the exact committed configuration', async (t) => {
  const f = fixture(t), model = modelFixture(f);
  await model.synchronize(); assert.equal(model.snapshot().phase, 'ready');
  const first = f.calls.find(([name]) => name === 'register')[1];
  assert.equal(first.proposal.expected_version, null); assert.equal(first.proposal.endpoint, 'https://provider.example/v1');
  assert.equal(model.snapshot().profile.record.profile_version, 1);
  await model.synchronize(); assert.equal(f.calls.filter(([name]) => name === 'register').length, 1);
  model.select(selectedGenerationModel(modelSettings({ baseUrl: 'https://other.example/v1', credentialEnv: 'REPLACEMENT_KEY' }), modelOptions), true);
  await model.synchronize(); assert.equal(model.snapshot().phase, 'ready');
  const second = f.calls.filter(([name]) => name === 'register')[1][1];
  assert.equal(second.proposal.config_id, first.proposal.config_id); assert.equal(second.proposal.expected_version, 1);
  assert.notEqual(second.proposal.credential_ref, first.proposal.credential_ref); assert.notEqual(second.idempotency_key, first.idempotency_key);
  assert.equal(model.snapshot().profile.record.profile_version, 2);
  assert.equal(f.calls.some(([name]) => ['credential', 'prepare', 'confirm', 'resolve', 'dialog'].includes(name)), false);
});

test('lost backend or IPC registration replies retain the exact request and only explicit resolution can unlock it', async (t) => {
  for (const fault of ['backend', 'ipc']) {
    const f = fixture(t), bridge = modelBridge(f), entered = [];
    if (fault === 'backend') { const register = f.profiles.register; f.profiles.register = async (request) => { await register(request); throw new Error('lost'); }; }
    if (fault === 'ipc') { const register = bridge.registerGenerationProfile; bridge.registerGenerationProfile = async (request) => {
      entered.push(request); await register(request); return { ok: false, code: 'GENERATION_CHANNEL_UNAVAILABLE' };
    }; }
    const model = new GenerationConfigurationModel(bridge, () => 'original_model_request');
    const selected = selectedGenerationModel(modelSettings(), modelOptions); model.select(selected, true);
    await model.synchronize(); assert.equal(model.snapshot().phase, 'unknown');
    model.select({ ...selected, endpoint: 'https://replacement.example/v1' }, true);
    await model.synchronize(); assert.equal(model.snapshot().phase, 'unknown');
    assert.equal(f.calls.filter(([name]) => name === 'register').length, 1);
    model.select(selected, true); await model.synchronize(); await model.resolve();
    assert.equal(model.snapshot().phase, 'ready');
    assert.equal(f.calls.filter(([name]) => name === 'register').length, 1);
    assert.equal(f.calls.filter(([name]) => name === 'resolveRegister').length, fault === 'backend' ? 1 : 0);
    assert.equal(f.calls.some(([name]) => ['credential', 'prepare', 'confirm'].includes(name)), false);
  }
});

test('profile model restores pending mutation from real encrypted main history under a new handshake', async (t) => {
  const j = await journalFixture(t), f = fixture(t, undefined, j.reopen());
  const register = f.profiles.register; f.profiles.register = async (request) => { await register(request); throw new Error('lost'); };
  const model = modelFixture(f); await model.synchronize(); const original = model.snapshot().mutation; f.ipc.close();
  const next = fixture(t, undefined, j.reopen(), 'restarted_instance'); next.state.record = structuredClone(f.state.record);
  const restored = modelFixture(next); await restored.synchronize();
  assert.equal(restored.snapshot().phase, 'unknown'); assert.equal(restored.snapshot().mutation.handle, original.handle);
  await restored.resolve(); assert.equal(restored.snapshot().phase, 'ready');
  assert.equal(next.calls.some(([name]) => ['register', 'credential', 'prepare', 'confirm'].includes(name)), false);
  assert.equal(next.calls.find(([name]) => name === 'resolveRegister')[1].instance_id, 'restarted_instance');
});

test('late selection changes before registration stop mutation; late registration cannot select another model', async (t) => {
  for (const phase of ['inspect', 'register']) {
    const f = fixture(t), entered = deferred(), gate = deferred();
    const original = phase === 'inspect' ? f.profiles.get : f.profiles.register;
    f.profiles[phase === 'inspect' ? 'get' : 'register'] = async (request) => { const result = await original(request); entered.resolve(); await gate.promise; return result; };
    const model = modelFixture(f), pending = model.synchronize(); await entered.promise;
    model.select(selectedGenerationModel({ ...modelSettings(), modelName: 'second_model' }, modelOptions), true);
    gate.resolve(); await pending;
    assert.equal(model.snapshot().phase, 'idle'); assert.equal(model.snapshot().profile, null);
    assert.equal(f.calls.filter(([name]) => name === 'register').length, phase === 'register' ? 1 : 0);
  }
});

test('registration refuses revoked heads, inactive selection mode and unavailable service without granting execution', async (t) => {
  const f = fixture(t), model = modelFixture(f); await model.synchronize();
  f.state.record.status = 'revoked'; f.state.record.revoked_at = '2026-12-07T00:02:00Z';
  await model.synchronize(); assert.equal(model.snapshot().code, 'GENERATION_PROFILE_REVOKED');
  const get = f.profiles.get; f.profiles.get = async (request) => ({ ...await get(request), selection_mode: 'registered_only' });
  await model.synchronize(); assert.equal(model.snapshot().code, 'GENERATION_PROFILE_NOT_ACTIVE');
  model.select(selectedGenerationModel(modelSettings(), modelOptions), false); const count = f.calls.length;
  await model.synchronize(); await model.resolve(); assert.equal(f.calls.length, count);
  assert.equal(f.calls.filter(([name]) => name === 'register').length, 1);
});

test('settings controller reuses the original encrypted API Key reference without decrypting it', async (t) => {
  const f = await vaultFixture(t);
  const input = selectedGenerationModel(modelSettings({ baseUrl: f.credential.baseUrl,
    credentialEnv: '', credentialRef: f.credential.reference }), modelOptions);
  const model = new GenerationConfigurationModel(modelBridge(f)); model.select(input, true);
  await model.synchronize(); assert.equal(model.snapshot().phase, 'ready');
  assert.deepEqual(model.snapshot().profile.credential, f.credential);
  assert.equal(f.reads, 0);
  assert.equal(f.calls.some(([name]) => ['credential', 'prepare', 'confirm', 'dialog'].includes(name)), false);
});

test('DeepSeek selection keeps explicit thinking/streaming and same-config active-Run refusal has no automatic retry', async (t) => {
  const f = fixture(t), model = new GenerationConfigurationModel(modelBridge(f));
  const input = selectedGenerationModel(modelSettings({ providerType: 'deepseek' }), { thinking: true, streaming: false });
  model.select(input, true); await model.synchronize(); assert.equal(model.snapshot().phase, 'ready');
  assert.equal(model.snapshot().profile.record.model_profile.api_profile, 'deepseek.chat-completions.v1');
  const request = f.calls.find(([name]) => name === 'register')[1];
  assert.equal(request.proposal.thinking, true); assert.equal(request.proposal.streaming, false);
  f.profiles.register = async (body) => { f.calls.push(['register', body]); throw new ProfileHttpError('DESKTOP_PROFILE_IN_USE', 409); };
  model.select({ ...input, thinking: false }, true); await model.synchronize();
  assert.equal(model.snapshot().phase, 'rejected'); assert.equal(model.snapshot().code, 'DESKTOP_PROFILE_IN_USE');
  assert.equal(f.calls.filter(([name]) => name === 'register').length, 2);
  await model.resolve(); assert.equal(model.snapshot().phase, 'rejected');
  assert.equal(f.calls.filter(([name]) => name === 'register').length, 2);
  assert.equal(f.calls.some(([name]) => ['prepare', 'confirm', 'credential'].includes(name)), false);
});
