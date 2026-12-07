import assert from 'node:assert/strict';
import { createCipheriv, createDecipheriv, randomBytes } from 'node:crypto';
import { chmod, mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { ProviderCredentialVault } from '../dist/electron/main/providerCredentials.js';

const request = { protocol: 'openai-compatible', baseUrl: 'https://provider.example/v1', apiKey: 'fixture-api-key' };
function encryption() {
  const key = randomBytes(32);
  return {
    isEncryptionAvailable: () => true,
    encryptString(value) {
      const iv = randomBytes(12);
      const cipher = createCipheriv('aes-256-gcm', key, iv);
      const encrypted = Buffer.concat([cipher.update(value, 'utf8'), cipher.final()]);
      return Buffer.concat([iv, cipher.getAuthTag(), encrypted]);
    },
    decryptString(value) {
      const cipher = createDecipheriv('aes-256-gcm', key, value.subarray(0, 12));
      cipher.setAuthTag(value.subarray(12, 28));
      return Buffer.concat([cipher.update(value.subarray(28)), cipher.final()]).toString('utf8');
    },
  };
}
async function fixture(t, storage = encryption()) {
  const directory = await mkdtemp(join(tmpdir(), 'devflow-vault-'));
  await chmod(directory, 0o700);
  t.after(() => rm(directory, { recursive: true, force: true }));
  return { directory, storage, vault: new ProviderCredentialVault(directory, storage) };
}

test('encrypted keys survive vault recreation without plaintext persistence or readback DTOs', async (t) => {
  const { directory, storage, vault } = await fixture(t);
  const result = await vault.save(request);
  assert.equal(result.ok, true);
  assert.deepEqual(Object.keys(result).sort(), ['credentialRef', 'ok']);
  const bytes = await readFile(join(directory, `${result.credentialRef}.bin`));
  assert.equal(bytes.includes(Buffer.from(request.apiKey)), false);
  assert.equal(bytes.includes(Buffer.from(request.baseUrl)), false);
  assert.equal(await new ProviderCredentialVault(directory, storage).read(result.credentialRef, request), request.apiKey);
  assert.equal(await vault.read(result.credentialRef, { ...request, baseUrl: request.baseUrl + '///' }), request.apiKey);
});

test('stored keys are scoped to both normalized API URL and protocol', async (t) => {
  const { vault } = await fixture(t);
  const { credentialRef } = await vault.save(request);
  for (const binding of [
    { ...request, baseUrl: 'https://other.example/v1' },
    { ...request, baseUrl: 'https://provider.example/v2' },
    { ...request, protocol: 'anthropic' },
  ]) await assert.rejects(vault.read(credentialRef, binding), /^Error: PROVIDER_CREDENTIAL_STORAGE_FAILED$/);
});

test('unavailable encryption and insecure fallback refuse persistence', async (t) => {
  for (const storage of [
    { ...encryption(), isEncryptionAvailable: () => false },
    { ...encryption(), getSelectedStorageBackend: () => 'basic_text' },
    { ...encryption(), encryptString: () => { throw new Error(request.apiKey); } },
  ]) {
    const { vault, directory } = await fixture(t, storage);
    assert.deepEqual(await vault.save(request), { ok: false, code: 'credential_storage' });
    assert.deepEqual(await readdir(directory), []);
  }
});

test('invalid keys, URLs and references never create files or select arbitrary paths', async (t) => {
  const { vault, directory } = await fixture(t);
  for (const input of [null, {}, [], { ...request, apiKey: '' }, { ...request, apiKey: 'space key' },
    { ...request, apiKey: 'header\r\ninjection' }, { ...request, apiKey: 'a'.repeat(4097) },
    { ...request, baseUrl: 'http://provider.example/v1' }, { ...request, baseUrl: 'https://user:pass@provider.example' },
    { ...request, baseUrl: 'https://provider.example?key=example' }, { ...request, unknown: true },
  ]) assert.deepEqual(await vault.save(input), { ok: false, code: 'invalid_config' });
  for (const ref of ['', '../secret', '..\\secret', '/absolute', 'bad-id']) {
    await assert.rejects(vault.read(ref, request), /^Error: PROVIDER_CREDENTIAL_STORAGE_FAILED$/);
    await assert.rejects(vault.remove(ref), /^Error: PROVIDER_CREDENTIAL_STORAGE_FAILED$/);
  }
  assert.deepEqual(await readdir(directory), []);
});

test('serialized writes retain independent references and deletion is idempotent', async (t) => {
  const { vault, directory } = await fixture(t);
  const results = await Promise.all(Array.from({ length: 12 }, (_, index) => vault.save({ ...request, apiKey: `fixture-key-${index}` })));
  assert.ok(results.every((result) => result.ok));
  assert.equal(new Set(results.map((result) => result.credentialRef)).size, 12);
  for (const [index, result] of results.entries()) assert.equal(await vault.read(result.credentialRef, request), `fixture-key-${index}`);
  await vault.remove(results[0].credentialRef);
  await vault.remove(results[0].credentialRef);
  await assert.rejects(vault.read(results[0].credentialRef, request), /^Error: PROVIDER_CREDENTIAL_STORAGE_FAILED$/);
  assert.equal((await readdir(directory)).length, 11);
});

test('corrupt, oversized and unauthenticated encrypted files fail without leaking contents', async (t) => {
  const { vault, directory } = await fixture(t);
  const { credentialRef } = await vault.save(request);
  for (const bytes of [Buffer.from(request.apiKey), Buffer.alloc(32769), Buffer.alloc(0)]) {
    await writeFile(join(directory, `${credentialRef}.bin`), bytes, { mode: 0o600 });
    await assert.rejects(vault.read(credentialRef, request), /^Error: PROVIDER_CREDENTIAL_STORAGE_FAILED$/);
  }
});

test('decrypted payload must retain the exact schema and usable secret', async (t) => {
  const storage = encryption();
  const { vault, directory } = await fixture(t, storage);
  const { credentialRef } = await vault.save(request);
  for (const value of [null, {}, { version: 1, ...request, extra: true }, { version: 1, ...request, apiKey: 'a\nb' }]) {
    await writeFile(join(directory, `${credentialRef}.bin`), storage.encryptString(JSON.stringify(value)), { mode: 0o600 });
    await assert.rejects(vault.read(credentialRef, request), /^Error: PROVIDER_CREDENTIAL_STORAGE_FAILED$/);
  }
});

test('Gemini credentials retain their protocol and cannot be reused for compatible endpoints', async (t) => {
  const { vault } = await fixture(t);
  const input = { ...request, protocol: 'gemini', baseUrl: 'https://generativelanguage.googleapis.com/v1beta' };
  const result = await vault.save(input);
  assert.equal(result.ok, true);
  assert.equal(await vault.read(result.credentialRef, input), request.apiKey);
  await assert.rejects(vault.read(result.credentialRef, { ...input, protocol: 'openai-compatible' }), /^Error: PROVIDER_CREDENTIAL_STORAGE_FAILED$/);
});
