import assert from 'node:assert/strict';
import { test } from 'node:test';
import { tmpdir } from 'node:os';
import { DesktopLifecycleClient } from '../dist/electron/main/backend/lifecycleClient.js';
import { DesktopLifecycleCodec } from '../dist/electron/main/backend/lifecycleCodec.js';
import { ApplicationBackend } from '../dist/electron/main/backend/applicationBackend.js';
import { documents } from './profile-fixtures.mjs';

const binding = { host: '127.0.0.1', port: 45123, token: 'ac'.repeat(32) };
function lifecycle(capabilities, fetch) {
  return new DesktopLifecycleClient(binding, { protocol_version: 1, launch_id: 'launch_one', instance_id: 'desktop_instance',
    host: binding.host, port: binding.port, phase: 'listening', versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 },
    capabilities, compatible: true, proof: 'b'.repeat(64) }, new DesktopLifecycleCodec(), { fetch });
}

test('original lifecycle caches the profile channel; other capabilities cannot imply profile access', () => {
  for (const capabilities of [[], ['desktop-generation.v1'], ['run.observe']]) {
    const owner = lifecycle(capabilities);
    assert.throws(() => owner.createProfilesClient(), { code: 'PROFILE_CAPABILITY_UNAVAILABLE' });
    owner.close();
  }
  const owner = lifecycle(['desktop-profiles.v1']);
  assert.equal(owner.createProfilesClient(), owner.createProfilesClient());
  owner.close();
  assert.throws(() => owner.createProfilesClient(), { code: 'LIFECYCLE_CLOSED' });
});

test('root retirement cancels original profile work and prohibits further authenticated requests', async () => {
  let entered;
  const started = new Promise((resolve) => { entered = resolve; });
  const owner = lifecycle(['desktop-profiles.v1'], async (_url, options) => {
    entered();
    return new Promise((_resolve, reject) => options.signal.addEventListener('abort', () => reject(new Error('cancelled')), { once: true }));
  });
  const profiles = owner.createProfilesClient();
  const result = profiles.list(documents().ListRequest);
  await started;
  owner.retire();
  await assert.rejects(result, { code: 'PROFILE_CLOSED' });
  await assert.rejects(profiles.list(documents().ListRequest), { code: 'PROFILE_CLOSED' });
});

test('application main mode is explicit and native composition cannot exist before original readiness', () => {
  for (const mode of ['metadata', 'readonly_agent', 'logical_agent']) {
    const backend = new ApplicationBackend(tmpdir(), tmpdir(), { mode });
    assert.equal(backend.profilesClient(), undefined);
    assert.equal(backend.generationClient(), undefined);
    assert.equal(backend.logicalGenerationBackend(), undefined);
    assert.equal(backend.logicalObservationTransport(), undefined);
    assert.throws(() => backend.createNativeAgent({}), { code: 'GENERATION_UNAVAILABLE' });
  }
  assert.throws(() => new ApplicationBackend(tmpdir(), tmpdir(), { mode: 'renderer_selected' }), /Invalid backend startup mode/);
});
