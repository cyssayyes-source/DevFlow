import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { isAbsolute, join, resolve } from 'node:path';
import { app, safeStorage } from 'electron';
import { ProviderCredentialVault } from '../dist/electron/main/providerCredentials.js';
import { GenerationCredentialReader } from '../dist/electron/main/backend/generationCredentials.js';

const profile = process.argv.find((value) => value.startsWith('--credential-test-profile='))?.split('=')[1];
if (!profile || !isAbsolute(profile)) throw new Error('TEST_PRIVATE_PROFILE_REQUIRED');
app.setPath('userData', resolve(profile));
const watchdog = setTimeout(() => app.exit(1), 20_000);

async function verify() {
  await app.whenReady();
  assert.equal(app.getPath('userData'), resolve(profile));
  assert.equal(safeStorage.isEncryptionAvailable(), true);
  const directory = join(profile, 'provider-credentials');
  const input = { protocol: 'openai-compatible', baseUrl: 'https://offline.example/v1', apiKey: 'c83-fixture-only-api-key' };
  let decryptions = 0;
  const storage = {
    isEncryptionAvailable: () => safeStorage.isEncryptionAvailable(),
    encryptString: (value) => safeStorage.encryptString(value),
    decryptString: (value) => { decryptions += 1; return safeStorage.decryptString(value); },
  };
  const vault = new ProviderCredentialVault(directory, storage);
  const result = await vault.save(input);
  assert.equal(result.ok, true);
  assert.equal(decryptions, 0);
  const encrypted = await readFile(join(directory, `${result.credentialRef}.bin`));
  assert.equal(encrypted.includes(Buffer.from(input.apiKey)), false);
  assert.equal(encrypted.includes(Buffer.from(input.baseUrl)), false);
  const reader = new GenerationCredentialReader(new ProviderCredentialVault(directory, storage), () => {
    throw new Error('TEST_ENV_FALLBACK_FORBIDDEN');
  });
  const source = { kind: 'vault', reference: result.credentialRef, protocol: input.protocol, baseUrl: input.baseUrl };
  const provider = { purpose: 'generation', trusted_local_development: false,
    api_profile: 'openai.responses.v1', endpoint: input.baseUrl };
  assert.equal(await reader.read(source, provider), input.apiKey);
  assert.equal(decryptions, 1);
  await assert.rejects(reader.read(source, { ...provider, endpoint: 'https://other.example/v1' }),
    { code: 'GENERATION_CREDENTIAL_UNAVAILABLE' });
  assert.equal(decryptions, 1);
  await vault.remove(result.credentialRef);
  assert.deepEqual(await readdir(directory), []);
  await assert.rejects(reader.read(source, provider), { code: 'GENERATION_CREDENTIAL_UNAVAILABLE' });
  console.log(JSON.stringify({ safeStorage: true, encryptedPersistence: true, recreatedVaultRead: true,
    targetBound: true, removed: true, decryptions }));
}

verify().then(() => { clearTimeout(watchdog); app.exit(0); }, (error) => {
  clearTimeout(watchdog);
  console.error(error);
  app.exit(1);
});
