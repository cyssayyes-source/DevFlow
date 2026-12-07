import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { isAbsolute, join, resolve } from 'node:path';
import { app, safeStorage } from 'electron';
import { GenerationProfileJournal } from '../dist/electron/main/backend/generationProfileJournal.js';
import { NativeDesktopAgent } from '../dist/electron/main/backend/nativeDesktopAgent.js';
import { documents } from './profile-fixtures.mjs';

const profile = process.argv.find((value) => value.startsWith('--journal-test-profile='))?.split('=')[1];
const phase = process.argv.find((value) => value.startsWith('--phase='))?.split('=')[1];
if (!profile || !isAbsolute(profile) || !['write', 'read'].includes(phase)) throw new Error('TEST_PRIVATE_PROFILE_REQUIRED');
app.setPath('userData', resolve(profile));
const watchdog = setTimeout(() => app.exit(1), 20_000);
const handle = '55555555-5555-4555-8555-555555555555';

async function verify() {
  await app.whenReady();
  assert.equal(app.getPath('userData'), resolve(profile));
  const journal = new GenerationProfileJournal(join(profile, 'generation-profiles'), safeStorage);
  const fixture = documents();
  const mutation = { operation: 'register', request: fixture.RegisterRequest,
    credential: { kind: 'environment', name: 'C85_FAKE_UNUSED_ENVIRONMENT' } };
  if (phase === 'write') {
    assert.deepEqual(await journal.load(), []);
    await journal.save([{ handle, mutation, result: null }]);
    const bytes = await readFile(join(profile, 'generation-profiles/profiles.bin'));
    assert.equal(bytes.includes(Buffer.from(mutation.credential.name)), false);
    console.log(JSON.stringify({ phase, durablePending: true, encrypted: true }));
    return;
  }
  let resolutions = 0;
  const unexpected = async () => { throw new Error('TEST_UNEXPECTED_DISPATCH_OR_CREDENTIAL'); };
  const profiles = { instanceId: 'new_desktop_instance', register: unexpected, revoke: unexpected, get: unexpected,
    resolveRevoke: unexpected, async resolveRegister(request) {
      resolutions += 1;
      assert.deepEqual(request, { ...mutation.request, instance_id: profiles.instanceId });
      return { ...fixture.MutationResult, instance_id: profiles.instanceId,
        receipt: { ...fixture.MutationResult.receipt, completed_at: fixture.ProfileRecord.created_at } };
    } };
  const agent = new NativeDesktopAgent(profiles, { instanceId: profiles.instanceId,
    prepare: unexpected, confirm: unexpected, resolve: unexpected, revoke: unexpected }, {
    profileJournal: journal, context: () => null, readiness: unexpected, observeRun: unexpected, readCredential: unexpected,
  });
  try {
    const entries = await agent.restoreProfiles();
    assert.equal(entries[0].handle, handle); assert.equal(entries[0].result.outcome, 'unknown');
    assert.equal((await agent.resolveMutation(handle)).outcome, 'observed');
    assert.equal((await journal.load())[0].result.outcome, 'observed');
    assert.equal(resolutions, 1);
    console.log(JSON.stringify({ phase, originalHandle: true, restartedInstance: true, resolutions, mutations: 0, credentialReads: 0 }));
  } finally { agent.close(); }
}

verify().then(() => { clearTimeout(watchdog); app.exit(0); }, (error) => {
  clearTimeout(watchdog); console.error(error); app.exit(1);
});
