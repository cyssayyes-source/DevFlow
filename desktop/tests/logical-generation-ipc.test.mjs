import assert from 'node:assert/strict';
import { createCipheriv, createDecipheriv, randomBytes } from 'node:crypto';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve, sep } from 'node:path';
import { test } from 'node:test';
import { LogicalGenerationIpc } from '../dist/electron/main/backend/generationIpc.js';
import { LogicalDesktopAgent } from '../dist/electron/main/backend/nativeDesktopAgent.js';
import { GenerationProfileJournal } from '../dist/electron/main/backend/generationProfileJournal.js';
import { GenerationAttemptJournal } from '../dist/electron/main/backend/generationAttemptJournal.js';
import { GenerationCredentialReader } from '../dist/electron/main/backend/generationCredentials.js';
import { ProviderCredentialVault } from '../dist/electron/main/providerCredentials.js';
import { documents } from './logical-generation-fixtures.mjs';
import { record, envelope } from './logical-profile-fixtures.mjs';
import { run } from './generation-fixtures.mjs';
import { GenerationSendModel } from '../src/renderer/features/workbench/generationSendModel.ts';
import { GenerationConfigurationModel } from '../src/renderer/features/workbench/generationConfigurationModel.ts';
import { GenerationHistoryModel } from '../src/renderer/features/workbench/generationHistoryModel.ts';

const fakeSecret = 'FAKE_C104_API_KEY';
const workspace = { id: 'workspace_one', canonical_root: documents().PreparedGeneration.canonical_root, name: 'Original', created_at: '2026-12-07T00:00:00Z' };
const session = { id: 'session_one', workspace_id: workspace.id, title: 'Task', created_at: workspace.created_at, archived_at: null, current_run: null };
const value = (reply) => { assert.equal(reply.ok, true, JSON.stringify(reply)); return reply.value; };
const refused = (reply, code) => assert.deepEqual(reply, { ok: false, code });
const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };
function fixture(t, { profileJournal, attemptJournal, reader, instanceId = 'desktop_instance' } = {}) {
  const calls = [], handlers = new Map(), sender = {}, frame = {}, event = { sender, senderFrame: frame };
  const state = { document: {}, current: null, summary: null, observed: null, available: true,
    health: 'healthy', now: Date.parse('2026-12-07T00:01:00Z'), loseConfirm: false, losePrepare: false, selectionMode: 'current_on_prepare' };
  const proposal = (changes = {}) => ({ requestId: 'profile_key', configId: 'config_one', expectedVersion: null,
    providerId: 'openai', endpoint: 'https://provider.example/v1', modelId: 'model_one',
    credential: { kind: 'environment', name: 'TEST_C104_KEY' }, thinking: false, streaming: true, ...changes });
  const mutation = (request, action = 'register') => ({ ...envelope(), instance_id: instanceId, selection_mode: state.selectionMode,
    record: structuredClone(state.current), receipt: { action, idempotency_key: request.idempotency_key,
      config_id: state.current.proposal.config_id, config_version: state.current.profile_version, profile_sha256: state.current.profile_sha256,
      completed_at: action === 'register' ? state.current.created_at : state.current.revoked_at } });
  const profiles = { instanceId,
    async get(request) { calls.push(['get', request]); return { ...envelope(), instance_id: instanceId,
      selection_mode: state.selectionMode, record: structuredClone(state.current) }; },
    async register(request) {
      calls.push(['register', structuredClone(request)]);
      const p = request.proposal;
      state.current = record({ config_id: p.config_id, version: (p.expected_version ?? 0) + 1, provider: p.provider_id });
      state.current.proposal = structuredClone(p);
      Object.assign(state.current.provider_binding, { endpoint: p.endpoint, credential_ref: p.credential_ref });
      state.current.model_profile.model_id = p.model_id;
      return mutation(request);
    },
    async resolveRegister(request) { calls.push(['resolve-register', structuredClone(request)]); return mutation(request); },
    async revoke(request) { calls.push(['revoke-profile', structuredClone(request)]);
      state.current = { ...state.current, status: 'revoked', revoked_at: '2026-12-07T00:02:00Z' }; return mutation(request, 'revoke'); },
    async resolveRevoke(request) { calls.push(['resolve-revoke', structuredClone(request)]); return mutation(request, 'revoke'); },
  };
  const generation = { instanceId,
    async prepare(request) {
      calls.push(['prepare', structuredClone(request)]);
      const summary = documents(request.request.model.provider_id).PreparedGeneration;
      summary.contract_version = request.contract_version;
      summary.instance_id = instanceId; summary.request = structuredClone(request.request); summary.idempotency_key = request.idempotency_key;
      summary.intent.confirmation_scope = request.confirmation_scope;
      for (const key of ['provider_binding', 'model_profile', 'profile_id', 'profile_version', 'profile_sha256', 'tool_catalog', 'capabilities']) {
        summary[key] = structuredClone(state.current[key]);
      }
      summary.thinking = state.current.proposal.thinking; summary.streaming = state.current.proposal.streaming;
      summary.sources = (request.request.source_message_ids ?? []).map((id) => ({ id, version: 1, content_hash: 'a'.repeat(64) }));
      summary.status = { ...summary.status, instance_id: instanceId, intent: summary.intent };
      state.summary = summary; state.observed = summary.status;
      if (state.losePrepare) throw new Error('lost prepare reply');
      return structuredClone(summary);
    },
    async confirm(request) {
      assert.equal(request.secret, fakeSecret); calls.push(['confirm', { ...request, secret: '<redacted>' }]);
      state.observed = { ...state.observed, instance_id: instanceId, state: 'consumed', run: run(), confirmable: false,
        authorization: 'active', credential_state: 'installed', confirmation_id: request.confirmation_id,
        worker_state: 'finished', execution: 'started', observation_id: 2 };
      if (state.loseConfirm) throw new Error('lost confirm reply');
      return structuredClone(state.observed);
    },
    async resolve(request) { calls.push(['resolve', structuredClone(request)]); return { ...structuredClone(state.observed), instance_id: instanceId }; },
    async revoke(request) { calls.push(['revoke-run', structuredClone(request)]); return state.observed; },
  };
  const connection = { async listWorkspaces() { calls.push(['workspaces']); return { items: [workspace], next_cursor: null }; },
    async request(request) { assert.equal(request.operation, 'listSessions'); calls.push(['sessions']);
      return { status: 200, body: { items: [session], next_cursor: null } }; } };
  const backend = { profilesClient: () => state.available ? profiles : undefined, generationClient: () => state.available ? generation : undefined,
    workbenchTransport: () => state.available ? connection : undefined,
    createNativeAgent(options) {
      calls.push(['create-agent']);
      assert.equal('showMessageBox' in options, false);
      return new LogicalDesktopAgent(profiles, generation, { ...options,
        readiness: async () => ({ protocol_version: 1, instance_id: instanceId, phase: 'ready', health: state.health,
          health_revision: 1, compatible: true, admission_open: state.health === 'healthy', reason_code: null }),
        observeRun: async () => { throw new Error('unused'); },
        readCredential: (name) => { calls.push(['credential', name]); return fakeSecret; }, now: () => state.now });
    } };
  state.backend = backend;
  const ipc = new LogicalGenerationIpc({ handle: (name, fn) => handlers.set(name, fn), removeHandler: (name) => handlers.delete(name) },
    (e) => e.sender === sender && e.senderFrame === frame, () => state.backend, () => state.document, reader, profileJournal, attemptJournal);
  t.after(() => ipc.close());
  const invoke = (operation, ...args) => handlers.get(`generation:${operation}`)(event, ...args);
  const register = async (changes) => value(await invoke('register-profile', proposal(changes)));
  const input = async (changes = {}) => {
    const selection = value(await invoke('select-workspace', { workspaceId: workspace.id, sessionId: session.id }));
    return { requestId: 'send_key', selectionId: selection.selectionId, configId: 'config_one', text: 'Read the original source',
      maxLoops: 6, ...changes };
  };
  return { ipc, invoke, input, register, proposal, state, calls, generation, profiles, backend, handlers, event };
}
const count = (f, name) => f.calls.filter(([operation]) => operation === name).length;

test('renderer Send owner uses original logical main profile/selection/journals/start and secretless lost-reply resolution', async (t) => {
  const f = fixture(t), bridge = {
    getGenerationState: () => f.invoke('state'), inspectGenerationProfile: (input) => f.invoke('inspect-profile', input),
    registerGenerationProfile: (input) => f.invoke('register-profile', input), resolveGenerationProfile: (handle) => f.invoke('resolve-profile', handle),
    invalidateGenerationSelection: () => f.invoke('invalidate-selection'), selectGenerationWorkspace: (input) => f.invoke('select-workspace', input),
    sendGenerationRun: (input) => f.invoke('send-run', input), resolveGenerationRun: (handle) => f.invoke('resolve-run', handle),
  };
  const configuration = new GenerationConfigurationModel(bridge, () => 'configuration_request');
  configuration.select({ providerConfigId: 'settings_openai', providerId: 'openai', endpoint: 'https://provider.example/v1',
    modelId: 'model_one', credential: { kind: 'environment', name: 'TEST_C104_KEY' }, thinking: false, streaming: true }, true);
  const history = new GenerationHistoryModel(bridge); history.available(true);
  const model = new GenerationSendModel(bridge, configuration, history, () => 'original_renderer_send');
  model.select({ workspaceId: workspace.id, sessionId: session.id, currentRun: null, selectionKey: 'original_model', archived: false, available: true });
  await new Promise((resolve) => setImmediate(resolve));
  f.state.loseConfirm = true;
  assert.equal(await model.send('Keep original draft', 13), null);
  assert.equal(model.block(13), 'GENERATION_RESOLVE_REQUIRED');
  assert.equal(await model.send('Do not substitute', 14), null);
  const resolved = await model.resolve();
  assert.deepEqual(resolved, { workspaceId: workspace.id, sessionId: session.id, runId: 'run_one', text: 'Keep original draft' });
  assert.equal(count(f, 'register'), 1); assert.equal(count(f, 'prepare'), 1); assert.equal(count(f, 'credential'), 1); assert.equal(count(f, 'confirm'), 1);
  assert.deepEqual(f.state.summary.request.execution_limits, { mode: 'loop_only.v1', max_loops: 13 });
  assert.equal(f.state.summary.request.history_selection, 'automatic.v1');
  assert.equal(Object.hasOwn(f.state.summary.request, 'source_message_ids'), false);
  assert.equal('budget' in f.state.summary.request, false);
  assert.equal(history.snapshot().entries[0].requestId, 'original_renderer_send');
});
function storage() {
  const key = randomBytes(32);
  return { isEncryptionAvailable: () => true, getSelectedStorageBackend: () => 'test-aes-gcm', encryptString(text) {
    const iv = randomBytes(12), cipher = createCipheriv('aes-256-gcm', key, iv);
    const bytes = Buffer.concat([cipher.update(text, 'utf8'), cipher.final()]); return Buffer.concat([iv, cipher.getAuthTag(), bytes]);
  }, decryptString(bytes) {
    const cipher = createDecipheriv('aes-256-gcm', key, bytes.subarray(0, 12)); cipher.setAuthTag(bytes.subarray(12, 28));
    return Buffer.concat([cipher.update(bytes.subarray(28)), cipher.final()]).toString('utf8');
  } };
}
async function journals(t) {
  const parent = resolve(tmpdir()), directory = await mkdtemp(join(parent, 'devflow-c104-')), encrypted = storage();
  t.after(async () => { assert.ok(resolve(directory).startsWith(parent + sep)); await rm(directory, { recursive: true, force: true }); });
  return { directory, encrypted, profileJournal: new GenerationProfileJournal(directory, encrypted),
    attemptJournal: new GenerationAttemptJournal(directory, encrypted) };
}

test('logical fixed channels reject foreign frames and old confirm without opening composition', async (t) => {
  const f = fixture(t);
  for (const [channel, handler] of f.handlers) {
    const args = channel.endsWith(':state') || channel.endsWith(':invalidate-selection') ? [] : [{}];
    refused(await handler({ ...f.event, sender: {} }, ...args), 'GENERATION_INVALID_REQUEST');
    refused(await handler({ ...f.event, senderFrame: {} }, ...args), 'GENERATION_INVALID_REQUEST');
    refused(await handler(f.event, ...args, {}), 'GENERATION_INVALID_REQUEST');
  }
  refused(await f.invoke('confirm-run', 'anything'), 'GENERATION_SEND_REQUIRED');
  assert.equal(f.calls.length, 0);
});

for (const providerId of ['openai', 'deepseek']) test(`${providerId} single IPC Send constructs only logical wire from original authenticated selection`, async (t) => {
  const f = fixture(t); await f.register({ providerId, thinking: providerId === 'deepseek' });
  const request = await f.input({ maxLoops: 17 });
  const result = value(await f.invoke('send-run', request));
  assert.equal(result.outcome, 'observed'); assert.equal(result.status.execution, 'started');
  const sent = f.calls.find(([name]) => name === 'prepare')[1];
  assert.equal(sent.contract_version, 'desktop-generation.v3'); assert.equal(sent.request.contract_version, 'logical-run.v2');
  assert.deepEqual(sent.request.execution_limits, { mode: 'loop_only.v1', max_loops: 17 });
  assert.equal('budget' in sent.request, false); assert.equal('deadline_seconds' in sent.request, false);
  assert.equal(sent.session_id, session.id); assert.equal(sent.request.model.configuration_ref, request.configId);
  assert.deepEqual(value(await f.invoke('send-run', request)), result);
  refused(await f.invoke('send-run', { ...request, maxLoops: 18 }), 'GENERATION_REQUEST_CHANGED');
  assert.equal(count(f, 'prepare'), 1); assert.equal(count(f, 'credential'), 1); assert.equal(count(f, 'confirm'), 1);
});

test('logical Send refuses missing loops, legacy budgets, fractional limits and forged authority before prepare', async (t) => {
  const f = fixture(t); await f.register(); const original = await f.input();
  for (const maximum of [0, -1, 1.2, '4', null]) {
    const response = await f.invoke('send-run', { ...original, maxLoops: maximum });
    assert.equal(response.ok, false); assert.equal(response.code, 'GENERATION_INVALID_DOCUMENT');
  }
  refused(await f.invoke('send-run', { ...original, maxLoops: Number.MAX_SAFE_INTEGER + 1 }), 'GENERATION_REQUEST_FAILED');
  for (const changes of [{ budget: {} }, { secret: fakeSecret }, { rootIdentity: 'forged' }, { endpoint: 'https://foreign.example' }]) {
    refused(await f.invoke('send-run', { ...original, ...changes }), 'GENERATION_INVALID_REQUEST');
  }
  const missing = { ...original }; delete missing.maxLoops;
  refused(await f.invoke('send-run', missing), 'GENERATION_INVALID_REQUEST');
  refused(await f.invoke('send-run', { ...missing, budget: {} }), 'GENERATION_INVALID_REQUEST');
  assert.equal(count(f, 'prepare'), 0); assert.equal(count(f, 'credential'), 0);
  const maximum = value(await f.invoke('prepare-run', { ...original, maxLoops: Number.MAX_SAFE_INTEGER }));
  assert.equal(maximum.outcome, 'prepared');
  assert.equal(f.state.summary.request.execution_limits.max_loops, Number.MAX_SAFE_INTEGER);
});

test('a schema-valid old budget receipt stays visible as a mutation but cannot enter logical IPC selection', async (t) => {
  const f = fixture(t), original = f.profiles.register;
  f.profiles.register = async (request) => {
    const result = await original(request);
    const old = record({ logical: false });
    result.record = { ...old, proposal: result.record.proposal, provider_binding: result.record.provider_binding };
    f.state.current = result.record;
    return result;
  };
  assert.equal((await f.register()).outcome, 'observed');
  const state = value(await f.invoke('state')); assert.equal(state.profiles.length, 0); assert.equal(state.mutations.length, 1);
  refused(await f.invoke('send-run', await f.input()), 'GENERATION_CONFIG_UNTRUSTED');
  assert.equal(count(f, 'prepare'), 0); assert.equal(count(f, 'credential'), 0);
});

test('prepare-only state never confirms and navigation invalidates a pending Send before credential upload', async (t) => {
  const entered = deferred(), release = deferred(), f = fixture(t);
  await f.register(); const request = await f.input();
  const prepared = value(await f.invoke('prepare-run', request)); assert.equal(prepared.outcome, 'prepared');
  assert.equal(count(f, 'credential'), 0);
  const prepare = f.generation.prepare;
  f.generation.prepare = async (input) => { entered.resolve(); await release.promise; return prepare(input); };
  const next = await f.input({ requestId: 'second_request' });
  const sending = f.invoke('send-run', next); await entered.promise;
  assert.deepEqual(await f.invoke('invalidate-selection'), { ok: true, value: null }); release.resolve();
  assert.equal((await sending).ok, false); assert.equal(count(f, 'credential'), 0); assert.equal(count(f, 'confirm'), 0);
  const history = value(await f.invoke('state'));
  assert.equal(history.attempts.length, 2);
  assert.equal(history.attempts[1].requestId, 'second_request');
  refused(await f.invoke('send-run', next), 'GENERATION_SELECTION_CHANGED');
});

test('selection invalidation needs no backend and refuses payloads or foreign frames without changing a valid selection', async (t) => {
  const f = fixture(t);
  assert.deepEqual(await f.invoke('invalidate-selection'), { ok: true, value: null });
  assert.equal(f.calls.length, 0);
  await f.register(); const request = await f.input();
  refused(await f.invoke('invalidate-selection', {}), 'GENERATION_INVALID_REQUEST');
  refused(await f.handlers.get('generation:invalidate-selection')({ ...f.event, senderFrame: {} }), 'GENERATION_INVALID_REQUEST');
  assert.equal(value(await f.invoke('send-run', request)).outcome, 'observed');
  const before = value(await f.invoke('state'));
  assert.deepEqual(await f.invoke('invalidate-selection'), { ok: true, value: null });
  assert.deepEqual(value(await f.invoke('state')), before);
  assert.equal(count(f, 'confirm'), 1);
});

test('encrypted profile and attempt journals reopen a lost upload as original receipt-only lookup', async (t) => {
  const j = await journals(t), f = fixture(t, j); await f.register(); f.state.loseConfirm = true;
  const request = await f.input({ maxLoops: 11 }), first = value(await f.invoke('send-run', request));
  assert.equal(first.outcome, 'unknown'); assert.equal(count(f, 'confirm'), 1);
  const retained = await j.attemptJournal.load();
  assert.equal(retained[0].sendAttempted, true); assert.ok(retained[0].confirmationId);
  assert.equal(JSON.stringify(retained).includes(fakeSecret), false);
  const originalBytes = await readFile(join(j.directory, 'attempts.bin')); assert.equal(originalBytes.includes(Buffer.from(fakeSecret)), false);
  f.ipc.close();
  const next = fixture(t, { profileJournal: new GenerationProfileJournal(j.directory, j.encrypted),
    attemptJournal: new GenerationAttemptJournal(j.directory, j.encrypted), instanceId: 'next_instance' });
  next.state.current = f.state.current; next.state.observed = f.state.observed;
  const restored = value(await next.invoke('state')).attempts[0];
  assert.equal(restored.handle, first.handle);
  assert.deepEqual(value(await next.invoke('send-run', request)), restored);
  refused(await next.invoke('send-run', { ...request, maxLoops: 12 }), 'GENERATION_REQUEST_CHANGED');
  const observed = value(await next.invoke('resolve-run', restored.handle));
  assert.equal(observed.status.execution, 'started'); assert.equal(observed.status.intent.instance_id, first.status.intent.instance_id);
  assert.equal(observed.status.instance_id, 'next_instance');
  assert.deepEqual(next.calls.filter(([name]) => ['prepare', 'confirm', 'credential', 'register'].includes(name)), []);
});

test('lost logical prepare persists one original attempt and cannot dispatch a replacement after restart', async (t) => {
  const j = await journals(t), f = fixture(t, j); await f.register(); f.state.losePrepare = true;
  const request = await f.input(); assert.equal((await f.invoke('send-run', request)).ok, false);
  const original = value(await f.invoke('state')).attempts[0]; assert.equal(original.status, null);
  f.ipc.close();
  const next = fixture(t, { profileJournal: new GenerationProfileJournal(j.directory, j.encrypted),
    attemptJournal: new GenerationAttemptJournal(j.directory, j.encrypted) });
  next.state.current = f.state.current;
  assert.deepEqual(value(await next.invoke('send-run', request)), original);
  refused(await next.invoke('resolve-run', original.handle), 'GENERATION_PREPARE_UNRESOLVED');
  assert.equal(count(next, 'prepare'), 0); assert.equal(count(next, 'credential'), 0);
});

test('each durable attempt barrier blocks the next phase on failure without rereading credentials', async (t) => {
  for (const failureAt of [1, 2, 3]) {
    let writes = 0;
    const f = fixture(t, { attemptJournal: { async load() { return []; }, async save() { if (++writes === failureAt) throw new Error('failed'); } } });
    await f.register(); const request = await f.input();
    refused(await f.invoke('send-run', request), 'GENERATION_ATTEMPT_STORAGE_FAILED');
    assert.equal(count(f, 'prepare'), failureAt === 1 ? 0 : 1);
    assert.equal(count(f, 'credential'), 0); assert.equal(count(f, 'confirm'), 0);
    refused(await f.invoke('send-run', request), 'GENERATION_ATTEMPT_STORAGE_FAILED');
  }
});

test('logical IPC reuses the saved API Key and original target without inheriting provider environment', async (t) => {
  const j = await journals(t), vault = new ProviderCredentialVault(join(j.directory, 'vault'), j.encrypted);
  const saved = await vault.save({ protocol: 'openai-compatible', baseUrl: 'https://provider.example/v1', apiKey: fakeSecret });
  assert.equal(saved.ok, true); let reads = 0;
  const reader = new GenerationCredentialReader({ async read(reference, target) { reads++; return vault.read(reference, target); } },
    () => assert.fail('no environment fallback'));
  const f = fixture(t, { ...j, reader });
  await f.register({ credential: { kind: 'vault', reference: saved.credentialRef, protocol: 'openai-compatible', baseUrl: 'https://provider.example/v1' } });
  assert.equal(reads, 0);
  const result = value(await f.invoke('send-run', await f.input({ maxLoops: 3 })));
  assert.equal(result.status.execution, 'started'); assert.equal(reads, 1); assert.equal(count(f, 'credential'), 0);
  assert.equal(JSON.stringify(value(await f.invoke('state'))).includes(fakeSecret), false);
});

test('current profile inspection preserves explicit record mode and a replaced connection cannot publish late results', async (t) => {
  const f = fixture(t); await f.register();
  const selected = { providerConfigId: 'saved_provider', providerId: 'openai', endpoint: 'https://provider.example/v1',
    modelId: 'model_one', credential: { kind: 'environment', name: 'TEST_C104_KEY' }, thinking: false, streaming: true };
  const entered = deferred(), release = deferred();
  f.profiles.get = async (request) => {
    entered.resolve(); await release.promise;
    return { ...envelope(), record: record({ config_id: request.config_id, logical: false }) };
  };
  const reading = f.invoke('inspect-profile', selected); await entered.promise;
  f.state.backend = { ...f.backend }; release.resolve();
  refused(await reading, 'GENERATION_DOCUMENT_CHANGED'); assert.equal(count(f, 'credential'), 0);
});
