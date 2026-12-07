import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { isAbsolute, join, resolve } from 'node:path';
import { app, safeStorage } from 'electron';
import { GenerationAttemptJournal } from '../dist/electron/main/backend/generationAttemptJournal.js';
import { NativeGenerationIpc } from '../dist/electron/main/backend/generationIpc.js';
import { status } from './generation-fixtures.mjs';

const profile = process.argv.find((value) => value.startsWith('--journal-test-profile='))?.split('=')[1];
const phase = process.argv.find((value) => value.startsWith('--phase='))?.split('=')[1];
if (!profile || !isAbsolute(profile) || !['write', 'read'].includes(phase)) throw new Error('TEST_PRIVATE_PROFILE_REQUIRED');
app.setPath('userData', resolve(profile));
const watchdog = setTimeout(() => app.exit(1), 20_000);
const original = { fingerprint: 'a'.repeat(64), configId: 'test_configuration', sendAttempted: true,
  confirmationId: '55555555-5555-4555-8555-555555555555', view: { requestId: 'test_request',
    handle: '66666666-6666-4666-8666-666666666666', workspaceId: 'workspace_one', sessionId: 'session_one',
    outcome: 'unknown', status: status() } };

async function verify() {
  await app.whenReady();
  const journal = new GenerationAttemptJournal(join(profile, 'generation-attempts'), safeStorage);
  if (phase === 'write') {
    assert.deepEqual(await journal.load(), []); await journal.save([original]);
    const bytes = await readFile(join(profile, 'generation-attempts/attempts.bin'));
    assert.equal(bytes.includes(Buffer.from(original.view.handle)), false);
    console.log(JSON.stringify({ phase, durableAttempt: true, encrypted: true })); return;
  }
  let resolutions = 0;
  const unexpected = async () => { throw new Error('TEST_UNEXPECTED_DISPATCH_OR_CREDENTIAL'); };
  const handlers = new Map(), event = {}, document = {}, profiles = {}, connection = {};
  const client = { instanceId: 'restarted_instance', prepare: unexpected, confirm: unexpected, revoke: unexpected,
    async resolve(request) {
      resolutions++;
      assert.deepEqual(request, { instance_id: client.instanceId, intent: original.view.status.intent });
      return { ...original.view.status, instance_id: client.instanceId };
    } };
  const backend = { profilesClient: () => profiles, generationClient: () => client, workbenchTransport: () => connection,
    createNativeAgent: () => ({ restoreProfiles: async () => [], close() {}, invalidate() {},
      prepare: unexpected, start: unexpected, revokeRun: unexpected }) };
  const ipc = new NativeGenerationIpc({ handle: (name, handler) => handlers.set(name, handler), removeHandler: (name) => handlers.delete(name) },
    (value) => value === event, () => backend, () => document, { read: unexpected }, undefined, journal);
  try {
    const state = await handlers.get('generation:state')(event);
    assert.equal(state.ok, true); assert.deepEqual(state.value.attempts, [original.view]);
    const result = await handlers.get('generation:resolve-run')(event, original.view.handle);
    assert.equal(result.ok, true); assert.equal(result.value.status.instance_id, client.instanceId);
    assert.deepEqual(result.value.status.intent, original.view.status.intent);
    assert.deepEqual((await journal.load())[0].view, result.value);
    assert.equal(resolutions, 1);
    console.log(JSON.stringify({ phase, originalHandle: true, originalIntent: true, restartedInstance: true,
      resolutions, mutations: 0, credentialReads: 0 }));
  } finally { ipc.close(); }
}
verify().then(() => { clearTimeout(watchdog); app.exit(0); }, (error) => {
  clearTimeout(watchdog); console.error(error); app.exit(1);
});
