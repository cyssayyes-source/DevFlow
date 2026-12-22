import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, mkdir, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { ApplicationBackend } from '../dist/electron/main/backend/applicationBackend.js';
import { OwnedBackend, BACKEND_AGENT_CAPABILITIES } from '../dist/electron/main/backend/ownedBackend.js';
import { DesktopLifecycleClient } from '../dist/electron/main/backend/lifecycleClient.js';
import { DesktopLifecycleCodec } from '../dist/electron/main/backend/lifecycleCodec.js';
import { LogicalDesktopAgent } from '../dist/electron/main/backend/nativeDesktopAgent.js';

const common = ['desktop.lifecycle', 'desktop.owner_watch', 'projection.read', 'run.observe', 'workbench.read', 'workbench.create'];
const json = (value) => Response.json(value, { headers: { 'cache-control': 'no-store' } });
async function fixture(t, { mode = 'logical_agent', capabilities = [...common, ...BACKEND_AGENT_CAPABILITIES.logical_agent] } = {}) {
  const directory = await mkdtemp(path.join(tmpdir(), 'devflow-c105-app-'));
  const installation = path.join(directory, 'installation'), bytes = Buffer.from('trusted launcher fixture');
  await mkdir(path.join(installation, 'python'), { recursive: true });
  await writeFile(path.join(installation, 'python/python.exe'), bytes);
  await writeFile(path.join(installation, 'build.json'), JSON.stringify({ owner: 'devflow-desktop-runtime', format: 1,
    platform: process.platform, python_sha256: createHash('sha256').update(bytes).digest('hex') }));
  const state = { calls: [], rootExit: null, listener: null, safe: true, disposed: 0, negotiation: null, target: null, options: null };
  const binding = { host: '127.0.0.1', port: 45231, token: 'bc'.repeat(32) };
  const client = new DesktopLifecycleClient(binding, { protocol_version: 1, launch_id: 'launch_one', instance_id: 'desktop_instance',
    host: binding.host, port: binding.port, phase: 'listening', versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 },
    capabilities, compatible: true, proof: 'a'.repeat(64) }, new DesktopLifecycleCodec(), { fetch: async (input, init) => {
      const url = new URL(input), body = init.body ? JSON.parse(init.body) : null;
      state.calls.push({ path: url.pathname, body });
      assert.equal(init.headers.Authorization ?? init.headers.authorization, `Bearer ${binding.token}`);
      if (url.pathname === '/desktop/v1/readiness') return json({ protocol_version: 1, instance_id: 'desktop_instance', phase: 'ready',
        health: 'healthy', health_revision: 1, compatible: true, admission_open: true, reason_code: null });
      if (url.pathname === '/desktop/v1/shutdown') {
        state.requestId ??= body.request_id;
        assert.equal(body.request_id, state.requestId);
      }
      if (url.pathname.startsWith('/desktop/v1/shutdown')) return json({ protocol_version: 1, instance_id: 'desktop_instance',
        request_id: state.requestId, phase: state.safe ? 'safe_to_exit' : 'draining', safe_to_exit: state.safe, active_runs: [],
        drain: { graph_writers_stopped: state.safe, model_requests_stopped: state.safe, processes_stopped: state.safe,
          reservations_settled: state.safe, business_flushed: state.safe, checkpoint_flushed: state.safe, artifacts_flushed: state.safe },
        evidence_refs: state.safe ? ['original_shutdown'] : [] });
      throw new Error(`Unexpected path ${url.pathname}`);
    } });
  t.mock.method(OwnedBackend, 'launch', async (target, negotiation, options) => {
    Object.assign(state, { target, negotiation, options });
    return { ok: true, backend: { connection: client, get state() { return { rootExit: state.rootExit }; },
      subscribe(listener) { state.listener = listener; }, async waitForExit() {
        if (!state.safe) return null;
        state.rootExit = { observation: 'exit', code: 0, signal: null }; state.listener?.({ rootExit: state.rootExit }); return state.rootExit;
      }, disposeAfterExit() { state.disposed++; } } };
  });
  const backend = new ApplicationBackend(installation, path.join(directory, 'data'), { mode, shutdownWaitMs: 50 });
  t.after(async () => {
    state.safe = true; await backend.cancelAndExit(); client.close();
    assert.equal(path.dirname(directory), path.resolve(tmpdir()));
    await rm(directory, { recursive: true, force: true });
  });
  return { backend, client, state };
}

test('logical application mode requires exact declared capabilities and preserves the 20 second launch gate', async (t) => {
  const f = await fixture(t);
  assert.equal(f.backend.logicalGenerationBackend(), undefined);
  const starting = f.backend.start(); assert.equal(f.backend.start(), starting); await starting;
  assert.equal(f.backend.state.phase, 'ready');
  assert.equal(f.state.target.mode, 'logical_agent'); assert.equal(f.state.options?.startupTimeoutMs, undefined);
  assert.deepEqual(f.state.negotiation.requiredCapabilities, ['desktop.lifecycle', 'projection.read', 'desktop.owner_watch',
    ...BACKEND_AGENT_CAPABILITIES.logical_agent]);
  assert.equal(f.state.negotiation.protocolVersion, 2);
  assert.equal(f.backend.profilesClient(), undefined); assert.equal(f.backend.generationClient(), undefined);
  assert.throws(() => f.backend.createNativeAgent({}), { code: 'GENERATION_UNAVAILABLE' });
  const composition = f.backend.logicalGenerationBackend(); assert.ok(composition);
  assert.equal(f.backend.logicalGenerationBackend(), composition);
  assert.equal(composition.generationClient(), f.client.createLogicalGenerationClient());
  assert.equal(composition.profilesClient(), f.client.createLogicalProfilesClient());
  assert.equal(composition.workbenchTransport(false), f.backend.workbenchTransport(false));
  assert.equal(f.backend.observationTransport().observationProtocol, 'frozen-v2');
  assert.equal(f.backend.logicalObservationTransport().observationProtocol, 'logical-observation.v1');
  const agent = composition.createNativeAgent({ context: () => null });
  assert.ok(agent instanceof LogicalDesktopAgent);
  assert.throws(() => composition.createNativeAgent({ context: () => null }), { code: 'GENERATION_BINDING_EXISTS' });
  assert.equal(f.state.calls.length, 1, 'composition never reads credentials, registers or prepares');
  assert.ok(!f.backend.state.capabilities.includes('run.recover'));
});

test('a missing independently negotiated logical capability never creates generation composition', async (t) => {
  for (const missing of BACKEND_AGENT_CAPABILITIES.logical_agent) {
    const f = await fixture(t, { capabilities: [...common, ...BACKEND_AGENT_CAPABILITIES.logical_agent.filter((name) => name !== missing),
      ...BACKEND_AGENT_CAPABILITIES.readonly_agent] });
    await f.backend.start(); assert.equal(f.backend.logicalGenerationBackend(), undefined);
    assert.equal(f.backend.profilesClient(), undefined);
  }
});

test('compaction mode requires its own profiles protocol while preserving automatic history v3', async (t) => {
  const mode = 'compaction_agent';
  const f = await fixture(t, { mode, capabilities: [...common, ...BACKEND_AGENT_CAPABILITIES[mode]] });
  await f.backend.start();
  assert.equal(f.state.target.mode, mode);
  assert.equal(f.state.options?.startupTimeoutMs, undefined);
  const composition = f.backend.logicalGenerationBackend();
  assert.equal(composition.profileProtocol, 'desktop-profiles.v4');
  assert.equal(composition.profilesClient(), f.client.createCompactionProfilesClient());
  assert.ok(composition.createNativeAgent({ context: () => null }) instanceof LogicalDesktopAgent);
  const old = await fixture(t, { mode, capabilities: [...common, ...BACKEND_AGENT_CAPABILITIES.logical_tools_agent] });
  await old.backend.start();
  assert.equal(old.backend.logicalGenerationBackend(), undefined);
});

test('explicit named-tools mode selects combined profiles and observation v2 after original readiness', async (t) => {
  const f = await fixture(t, { mode: 'logical_tools_agent',
    capabilities: [...common, ...BACKEND_AGENT_CAPABILITIES.logical_tools_agent] });
  await f.backend.start();
  assert.equal(f.state.target.mode, 'logical_tools_agent');
  assert.equal(f.state.options?.startupTimeoutMs, undefined);
  const composition = f.backend.logicalGenerationBackend(); assert.ok(composition);
  assert.equal(composition.profileProtocol, 'desktop-profiles.v3');
  assert.equal(composition.profilesClient(), f.client.createCombinedProfilesClient());
  assert.equal(f.backend.logicalObservationTransport().observationProtocol, 'logical-observation.v2');
  assert.ok(composition.createNativeAgent({ context: () => null }) instanceof LogicalDesktopAgent);
  assert.equal(f.state.calls.length, 1);
});

test('metadata and legacy application modes cannot adopt a logical grant from capabilities alone', async (t) => {
  for (const mode of ['metadata', 'readonly_agent']) {
    const f = await fixture(t, { mode, capabilities: [...common, ...BACKEND_AGENT_CAPABILITIES.logical_agent, ...BACKEND_AGENT_CAPABILITIES.readonly_agent] });
    await f.backend.start(); assert.equal(f.backend.logicalGenerationBackend(), undefined);
    assert.equal(Boolean(f.backend.profilesClient()), mode === 'readonly_agent');
  }
});

test('shutdown retires retained logical composition immediately and explicit retry preserves original stop identity', async (t) => {
  const f = await fixture(t); await f.backend.start();
  const composition = f.backend.logicalGenerationBackend(), profiles = composition.profilesClient();
  const agent = composition.createNativeAgent({ context: () => null });
  f.state.safe = false;
  assert.equal(await f.backend.cancelAndExit(), false);
  assert.equal(f.backend.logicalGenerationBackend(), undefined); assert.equal(f.backend.logicalObservationTransport(), undefined);
  assert.equal(composition.profilesClient(), undefined); assert.equal(composition.generationClient(), undefined);
  assert.throws(() => composition.createNativeAgent({}), { code: 'GENERATION_UNAVAILABLE' });
  await assert.rejects(agent.restoreProfiles(), { code: 'GENERATION_CLOSED' });
  assert.equal(f.state.disposed, 0);
  f.state.safe = true; assert.equal(await f.backend.cancelAndExit(), true);
  assert.equal(f.state.disposed, 1);
  assert.equal(new Set(f.state.calls.filter(({ path }) => path === '/desktop/v1/shutdown').map(({ body }) => body.request_id)).size, 1);
  await assert.rejects(profiles.get({ instance_id: 'desktop_instance', config_id: 'example', version: null }), { code: 'PROFILE_CLOSED' });
});

test('unexpected original root exit revokes retained logical services and agent authority', async (t) => {
  const f = await fixture(t); await f.backend.start();
  const composition = f.backend.logicalGenerationBackend();
  const agent = composition.createNativeAgent({ context: () => null });
  f.state.rootExit = { observation: 'exit', code: 17, signal: null }; f.state.listener({ rootExit: f.state.rootExit });
  assert.equal(f.backend.state.code, 'BACKEND_EXIT_UNVERIFIED');
  assert.equal(f.backend.logicalGenerationBackend(), undefined);
  assert.equal(composition.generationClient(), undefined);
  await assert.rejects(agent.restoreProfiles(), { code: 'GENERATION_CLOSED' });
});
