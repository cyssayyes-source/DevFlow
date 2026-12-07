import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { inspect } from 'node:util';
import { test } from 'node:test';
import { LogicalGenerationBroker, NativeGenerationBroker } from '../dist/electron/main/backend/generationBroker.js';
import { GenerationCredentialReader } from '../dist/electron/main/backend/generationCredentials.js';
import { LogicalDesktopGenerationClient, GenerationHttpError } from '../dist/electron/main/backend/generationClient.js';
import { LogicalObservationCodec } from '../dist/electron/main/backend/logicalObservationCodec.js';
import { BackendHttpTransport } from '../dist/electron/main/backend/httpTransport.js';
import { documents } from './logical-generation-fixtures.mjs';
import { documents as legacy, run } from './generation-fixtures.mjs';

const marker = 'FAKE_logical_send_credential!';
const ready = { protocol_version: 1, instance_id: 'desktop_instance', phase: 'ready', health: 'healthy',
  health_revision: 1, compatible: true, admission_open: true, reason_code: null };
const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };
function currentSnapshot(summary) {
  return { contract_version: 'logical-observation.v1', run: { ...run(), version: 9 }, question: null, approval: null,
    inputs: { items: [], next_after_input_seq: null, received_input_seq: 1, applied_input_seq: 0, context_revision: 0 },
    messages: { items: [], next_cursor: null }, tools: [], changes: [], validation_records: [],
    accounting: { contract_version: 'run-accounting.v1', run_id: run().id, limits_ref: 'a'.repeat(64),
      limits: { mode: 'loop_only.v1', max_loops: summary.request.execution_limits.max_loops },
      consumed: { logical_steps: 1, model_attempts: 2, tokens: 20, graph_steps: 3, active_seconds: 0.25 },
      reserved: { tokens: 100, active_seconds: 1 }, measurement_quality: 'measured' },
    next_tools_cursor: null, next_changes_cursor: null, next_validation_cursor: null };
}
function fixture(t, provider = 'openai', overrides = {}) {
  const values = documents(provider), summary = values.PreparedGeneration, calls = [];
  const source = { kind: 'vault', reference: '9f09083d-4ce4-4b33-8222-17791ab812a4',
    protocol: 'openai-compatible', baseUrl: summary.provider_binding.endpoint };
  const state = { context: { workspaceId: summary.workspace_id, sessionId: summary.session_id,
    canonicalRoot: summary.canonical_root, confirmationScope: summary.intent.confirmation_scope },
    ready: true, now: Date.parse('2026-12-07T00:01:00Z'), observed: values.GenerationStatus,
    secret: () => marker, snapshot: currentSnapshot(summary) };
  const vault = new GenerationCredentialReader({ async read(reference, scope) {
    calls.push({ operation: 'credential', reference, scope }); return state.secret();
  } }, () => { assert.fail('vault selection must not read the environment'); });
  const client = { instanceId: summary.instance_id,
    async prepare(request) { calls.push({ operation: 'prepare', request: structuredClone(request) }); return structuredClone(summary); },
    async resolve(request) { calls.push({ operation: 'resolve', request: structuredClone(request) }); return structuredClone(state.observed); },
    async confirm(request) {
      assert.equal(request.secret, marker); calls.push({ operation: 'confirm', request: { ...request, secret: '<redacted>' } });
      state.observed = { ...state.observed, state: 'consumed', run: run(), confirmable: false, confirmation_id: request.confirmation_id,
        credential_state: 'installed', authorization: 'active', worker_state: 'finished', execution: 'started', observation_id: 2 };
      return structuredClone(state.observed);
    },
    async revoke(request) {
      calls.push({ operation: 'revoke', request: structuredClone(request) });
      state.observed = { ...state.observed, state: state.observed.run ? 'consumed' : 'revoked', confirmable: false,
        authorization: 'revoked', observation_id: state.observed.observation_id + 1 };
      return structuredClone(state.observed);
    },
  };
  const options = { credentialBindings: [{ provider: structuredClone(summary.provider_binding), credential: source }],
    context: () => state.context, readiness: async () => {
      calls.push({ operation: 'readiness' }); return { ...ready, health: state.ready ? 'healthy' : 'faulted', admission_open: state.ready };
    },
    observeRun: async (id) => { calls.push({ operation: 'observe', id }); return structuredClone(state.snapshot); },
    beforeCredential: async (handle, confirmationId) => { calls.push({ operation: 'persist-attempt', handle, confirmationId }); },
    resolveCredential: vault.read.bind(vault), now: () => state.now, ...overrides };
  const broker = new LogicalGenerationBroker(client, options);
  t.after(() => broker.close());
  return { broker, client, values, summary, source, state, options, calls };
}
const count = (fixture, operation) => fixture.calls.filter((call) => call.operation === operation).length;

for (const provider of ['openai', 'deepseek']) test(`${provider} logical Send retains the exact loop count and reads only its original vault target once`, async (t) => {
  const f = fixture(t, provider, { showMessageBox: () => assert.fail('logical generation must not call native confirmation') });
  const original = structuredClone(f.values.PrepareRequest), item = await f.broker.prepare(f.values.PrepareRequest);
  assert.deepEqual(item.summary.request, original.request);
  assert.equal('budget' in item.summary.request, false);
  assert.ok(Object.isFrozen(item.summary.request.execution_limits));
  assert.equal(count(f, 'credential'), 0);
  await assert.rejects(f.broker.confirm(item.handle), { code: 'GENERATION_SEND_REQUIRED' });
  const result = await f.broker.start(item.handle);
  assert.equal(result.outcome, 'observed'); assert.equal(result.status.execution, 'started');
  assert.equal(result.status.run.status, 'queued');
  assert.deepEqual(f.calls.find((call) => call.operation === 'credential'), { operation: 'credential', reference: f.source.reference,
    scope: { protocol: f.source.protocol, baseUrl: f.source.baseUrl } });
  assert.ok(f.calls.findIndex((call) => call.operation === 'persist-attempt') < f.calls.findIndex((call) => call.operation === 'credential'));
  assert.equal(JSON.stringify([item, result]).includes(marker), false); assert.equal(inspect(f.broker).includes(marker), false);
  await assert.rejects(f.broker.start(item.handle), { code: 'GENERATION_RESOLVE_ONLY' });
  assert.equal((await f.broker.resolve(item.handle)).run.id, run().id);
  assert.equal(count(f, 'credential'), 1); assert.equal(count(f, 'confirm'), 1);
});

test('logical and legacy brokers reject mixed prepare requests before dispatch or credential lookup', async (t) => {
  const f = fixture(t);
  await assert.rejects(f.broker.prepare(legacy().PrepareRequest), { code: 'GENERATION_INVALID_DOCUMENT' });
  const old = new NativeGenerationBroker(f.client, f.options); t.after(() => old.close());
  await assert.rejects(old.prepare(f.values.PrepareRequest), { code: 'GENERATION_INVALID_DOCUMENT' });
  for (const extra of [{ budget: legacy().PrepareRequest.request.budget }, { execution_limits: { mode: 'loop_only.v1', max_loops: 0 } }]) {
    await assert.rejects(f.broker.prepare({ ...f.values.PrepareRequest, request: { ...f.values.PrepareRequest.request, ...extra } }),
      { code: 'GENERATION_INVALID_DOCUMENT' });
  }
  assert.equal(f.calls.length, 0);
});

test('original selection, canonical root, model binding and loop count cannot be replaced by a prepare response', async (t) => {
  for (const mutate of [
    (s) => { s.workspace_id = 'other'; }, (s) => { s.canonical_root = 'D:\\other'; },
    (s) => { s.request.execution_limits.max_loops += 1; },
    (s) => { s.provider_binding.config_version += 1; s.model_profile.config_version += 1; },
    (s) => { s.provider_binding.endpoint = 'https://other.example/v1'; },
  ]) {
    const f = fixture(t); mutate(f.summary);
    await assert.rejects(f.broker.prepare(f.values.PrepareRequest));
    assert.equal(count(f, 'credential'), 0); assert.equal(count(f, 'confirm'), 0);
  }
  const f = fixture(t); f.state.context.rootIdentity = 'other-identity';
  await assert.rejects(f.broker.prepare(f.values.PrepareRequest), { code: 'GENERATION_EVIDENCE_MISMATCH' });
});

test('reuse requires the original key/body and prepared intent while mutable caller inputs cannot change them', async (t) => {
  const f = fixture(t), request = structuredClone(f.values.PrepareRequest);
  const original = structuredClone(request);
  const item = await f.broker.prepare(request);
  request.request.execution_limits.max_loops = 99;
  assert.equal(item.summary.request.execution_limits.max_loops, original.request.execution_limits.max_loops);
  await assert.rejects(f.broker.prepare(request), { code: 'GENERATION_REQUEST_CHANGED' });
  assert.equal((await f.broker.prepare(original)).handle, item.handle);
  f.summary.intent.sha256 = 'f'.repeat(64); f.summary.status.intent.sha256 = 'f'.repeat(64);
  await assert.rejects(f.broker.prepare(original), { code: 'GENERATION_EVIDENCE_MISMATCH' });
  assert.equal(count(f, 'credential'), 0);
});

test('not-ready, expired and unconfirmable original intents never reach credential storage', async (t) => {
  for (const change of ['health', 'expiry', 'owner', 'received', 'scope']) {
    const f = fixture(t), { handle } = await f.broker.prepare(f.values.PrepareRequest);
    if (change === 'health') f.state.ready = false;
    if (change === 'expiry') f.state.now = Date.parse(f.summary.expires_at);
    if (change === 'owner') f.state.observed.instance_id = 'other';
    if (change === 'received') f.state.observed = { ...f.state.observed, confirmable: false, worker_state: 'running', confirmation_id: 'already_received' };
    if (change === 'scope') f.state.context.confirmationScope = 'other';
    await assert.rejects(f.broker.start(handle));
    assert.equal(count(f, 'credential'), 0); assert.equal(count(f, 'confirm'), 0);
  }
});

test('late vault completion rechecks document, health, expiry and retirement before any upload', async (t) => {
  for (const change of ['selection', 'invalidate', 'health', 'expiry', 'close']) {
    const f = fixture(t), entered = deferred(), secret = deferred();
    f.state.secret = async () => { entered.resolve(); return secret.promise; };
    const { handle } = await f.broker.prepare(f.values.PrepareRequest);
    const pending = f.broker.start(handle); await entered.promise;
    await assert.rejects(f.broker.start(handle), { code: 'GENERATION_RESOLVE_ONLY' });
    if (change === 'selection') f.state.context.sessionId = 'other';
    if (change === 'invalidate') f.broker.invalidate();
    if (change === 'health') f.state.ready = false;
    if (change === 'expiry') f.state.now = Date.parse(f.summary.expires_at);
    if (change === 'close') f.broker.close();
    secret.resolve(marker);
    assert.deepEqual(await pending, { outcome: 'not_sent', code: 'GENERATION_CONFIRMATION_NOT_SENT' });
    assert.equal(count(f, 'credential'), 1); assert.equal(count(f, 'confirm'), 0);
  }
});

test('attempt persistence failure prevents all credential access and keeps the handle resolve-only', async (t) => {
  const f = fixture(t, 'openai', { beforeCredential: async () => { throw new Error(marker); } });
  const { handle } = await f.broker.prepare(f.values.PrepareRequest);
  assert.deepEqual(await f.broker.start(handle), { outcome: 'not_sent', code: 'GENERATION_CONFIRMATION_NOT_SENT' });
  await assert.rejects(f.broker.start(handle), { code: 'GENERATION_RESOLVE_ONLY' });
  assert.equal(count(f, 'credential'), 0); assert.equal(count(f, 'confirm'), 0);
});

test('unknown upload outcome only resolves the original secretless receipt and never reads or sends again', async (t) => {
  const f = fixture(t);
  f.client.confirm = async () => { f.calls.push({ operation: 'confirm' }); throw new Error(marker); };
  const { handle } = await f.broker.prepare(f.values.PrepareRequest);
  assert.deepEqual(await f.broker.start(handle), { outcome: 'unknown', code: 'GENERATION_RESOLVE_REQUIRED' });
  assert.equal((await f.broker.resolve(handle)).confirmable, true);
  await assert.rejects(f.broker.start(handle), { code: 'GENERATION_RESOLVE_ONLY' });
  assert.equal(count(f, 'credential'), 1); assert.equal(count(f, 'confirm'), 1);
  assert.ok(f.calls.filter((call) => call.operation === 'resolve').every((call) => !('secret' in call.request)));
});

test('consumed revoke uses original logical observation version and retains the original key after reply loss', async (t) => {
  const f = fixture(t), { handle } = await f.broker.prepare(f.values.PrepareRequest);
  await f.broker.start(handle);
  new LogicalObservationCodec().validateResponse('getRun', 200, f.state.snapshot);
  const revoke = f.client.revoke; let first;
  f.client.revoke = async (request) => { first = structuredClone(request); throw new Error('lost reply'); };
  await assert.rejects(f.broker.revoke(handle, 'revoke_original'));
  f.state.snapshot.run.version = 20;
  await assert.rejects(f.broker.revoke(handle, 'replacement_key'), { code: 'GENERATION_REQUEST_CHANGED' });
  f.client.revoke = async (request) => { assert.deepEqual(request, first); return revoke(request); };
  assert.equal((await f.broker.revoke(handle, 'revoke_original')).authorization, 'revoked');
  assert.equal(first.expected_run_version, 9); assert.equal(count(f, 'observe'), 1);
});

test('revoke refuses legacy or foreign snapshots; only explicit version conflict permits a new observed version', async (t) => {
  const f = fixture(t), { handle } = await f.broker.prepare(f.values.PrepareRequest);
  await f.broker.start(handle);
  const original = structuredClone(f.state.snapshot);
  delete f.state.snapshot.accounting;
  await assert.rejects(f.broker.revoke(handle, 'revoke_original')); assert.equal(count(f, 'revoke'), 0);
  f.state.snapshot = structuredClone(original); f.state.snapshot.run.workspace_id = 'other';
  await assert.rejects(f.broker.revoke(handle, 'revoke_original')); assert.equal(count(f, 'revoke'), 0);
  f.state.snapshot = original;
  f.client.revoke = async () => { throw new GenerationHttpError('RUN_VERSION_CONFLICT', 409); };
  await assert.rejects(f.broker.revoke(handle, 'revoke_original'), { code: 'RUN_VERSION_CONFLICT' });
  f.state.snapshot.run.version = 20;
  f.client.revoke = async (request) => { assert.equal(request.expected_run_version, 20); return f.state.observed; };
  assert.equal((await f.broker.revoke(handle, 'new_explicit_action')).state, 'consumed');
});

test('real v2 HTTP broker and logical observation keep original request, one vault read/upload and live revoke version', async (t) => {
  const f = fixture(t, 'deepseek'), seen = [], token = 'a'.repeat(64);
  const server = createServer(async (request, response) => {
    const chunks = []; for await (const chunk of request) chunks.push(chunk);
    const value = chunks.length ? JSON.parse(Buffer.concat(chunks)) : null;
    seen.push({ path: request.url, value, authorization: request.headers.authorization });
    const result = request.url.endsWith('/prepare') ? f.summary
      : request.url.endsWith('/confirm') ? await f.client.confirm(value)
      : request.url.endsWith('/resolve') ? f.state.observed
      : request.url.endsWith('/revoke') ? await f.client.revoke(value) : f.state.snapshot;
    response.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store' }); response.end(JSON.stringify(result));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const binding = { host: '127.0.0.1', port: server.address().port, token };
  const listening = { protocol_version: 2, launch_id: 'launch_one', instance_id: 'desktop_instance', ...binding,
    phase: 'listening', versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 },
    capabilities: ['desktop.owner_watch', 'desktop-generation.v2', 'logical-observation.v1'],
    owner_watch: { transport: 'inherited_pipe', descriptor: 3, verified: true }, compatible: true, proof: 'c'.repeat(64) };
  delete listening.token;
  const client = new LogicalDesktopGenerationClient(binding, listening);
  const observation = new BackendHttpTransport(binding, new LogicalObservationCodec(), { observationProtocol: 'logical-observation.v1' });
  const broker = new LogicalGenerationBroker(client, { ...f.options,
    observeRun: async (id, signal) => (await observation.request({ operation: 'getRun', id }, { signal })).body });
  t.after(async () => { broker.close(); client.close(); observation.disconnect(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); });
  const { handle } = await broker.prepare(f.values.PrepareRequest);
  assert.equal((await broker.start(handle)).status.execution, 'started');
  assert.equal((await broker.revoke(handle, 'revoke_original')).authorization, 'revoked');
  assert.ok(seen.every((item) => item.authorization === `Bearer ${token}`));
  assert.deepEqual(seen[0].value, f.values.PrepareRequest);
  assert.equal(seen.filter((item) => item.value?.secret === marker).length, 1);
  assert.equal(count(f, 'credential'), 1);
  assert.ok(seen.some((item) => item.path === `/logical-observation/v1/runs/${run().id}`));
  assert.equal(seen.at(-1).value.expected_run_version, 9);
});
