import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { lstat, mkdir, mkdtemp, readFile, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { verifyWindowsPackage } from '../scripts/verify-windows-package.mjs';

const digest = (bytes) => createHash('sha256').update(bytes).digest('hex');
async function fixture(context) {
  const root = await mkdtemp(path.join(tmpdir(), 'devflow-package-verify-'));
  context.after(async () => {
    assert.equal(path.dirname(root), path.resolve(tmpdir()));
    assert.ok(path.basename(root).startsWith('devflow-package-verify-'));
    await rm(root, { recursive: true, force: true });
  });
  const backend = { owner: 'devflow-desktop-runtime', format: 1, platform: 'win32',
    python_sha256: digest('python'), wheel_sha256: 'a'.repeat(64), lock_sha256: 'b'.repeat(64) };
  const contents = { 'DevFlow.exe': 'electron', 'resources/app.asar': 'application',
    'resources/backend-runtime/python/python.exe': 'python', 'resources/backend-runtime/build.json': JSON.stringify(backend) };
  const files = [];
  for (const [name, bytes] of Object.entries(contents)) {
    await mkdir(path.dirname(path.join(root, name)), { recursive: true });
    await writeFile(path.join(root, name), bytes);
    files.push({ path: name, size_bytes: Buffer.byteLength(bytes), sha256: digest(bytes) });
  }
  const manifest = { owner: 'devflow-windows-package', format: 1, version: '0.1.0', platform: 'win32', arch: 'x64',
    electron_version: '45.6.1', electron_archive_sha256: 'c'.repeat(64), signing: 'unsigned', backend,
    npm_lock_sha256: 'd'.repeat(64), payload_sha256: digest(JSON.stringify(files)), files };
  const save = async () => {
    manifest.payload_sha256 = digest(JSON.stringify(manifest.files));
    await writeFile(path.join(root, 'package-manifest.json'), JSON.stringify(manifest));
  };
  await save();
  return { root, manifest, save };
}

test('valid payload binds exact original digest and backend interpreter', async (t) => {
  const { root, manifest } = await fixture(t);
  const value = await verifyWindowsPackage(root, { expectedPayloadSha256: manifest.payload_sha256 });
  assert.equal(value.manifest.files.length, 4);
  await assert.rejects(verifyWindowsPackage(root, { expectedPayloadSha256: 'e'.repeat(64) }), /unexpected payload/);
});

test('unlisted files are refused while ordinary empty directories carry no payload', async (t) => {
  const { root } = await fixture(t);
  await writeFile(path.join(root, 'credential.txt'), 'fake-only');
  await assert.rejects(verifyWindowsPackage(root), /unlisted/);
  await rm(path.join(root, 'credential.txt'));
  await mkdir(path.join(root, 'unlisted'));
  await verifyWindowsPackage(root);
});

test('same-size corruption and omitted files are refused', async (t) => {
  const { root } = await fixture(t);
  await writeFile(path.join(root, 'DevFlow.exe'), 'modified');
  await assert.rejects(verifyWindowsPackage(root), /file digest/);
  await rm(path.join(root, 'DevFlow.exe'));
  await assert.rejects(verifyWindowsPackage(root), /missing payload/);
});

test('Windows path aliases, duplicates and traversal are refused before reading', async (t) => {
  const { root, manifest, save } = await fixture(t);
  const original = structuredClone(manifest.files);
  for (const name of ['../outside', '/absolute', 'C:/outside', 'resources\\outside', 'resources/CON.txt',
    'resources/trailing.', 'resources/trailing ', 'resources/a:stream', 'resources//empty', 'devflow.EXE']) {
    manifest.files = [...original, { path: name, size_bytes: 1, sha256: 'f'.repeat(64) }];
    await save();
    await assert.rejects(verifyWindowsPackage(root), /unsafe relative path|duplicate relative path/);
  }
});

test('duplicate JSON fields and inconsistent runtime provenance are refused', async (t) => {
  const { root, manifest, save } = await fixture(t);
  await writeFile(path.join(root, 'package-manifest.json'), JSON.stringify(manifest).replace('"format":1', '"format":1,"format":1'));
  await assert.rejects(verifyWindowsPackage(root), /duplicate manifest field/);
  manifest.backend.wheel_sha256 = 'e'.repeat(64);
  await save();
  await assert.rejects(verifyWindowsPackage(root), /runtime manifest mismatch/);
});

test('directory junctions are refused without following their target', async (t) => {
  const { root } = await fixture(t);
  const outside = await mkdtemp(path.join(tmpdir(), 'devflow-package-target-'));
  const link = path.join(root, 'linked');
  try {
    await writeFile(path.join(outside, 'marker'), 'original');
    await symlink(outside, link, process.platform === 'win32' ? 'junction' : 'dir');
    await assert.rejects(verifyWindowsPackage(root), /linked payload/);
    assert.equal(await readFile(path.join(outside, 'marker'), 'utf8'), 'original');
  } finally {
    if (await lstat(link).catch(() => null)) await rm(link);
    assert.equal(path.dirname(outside), path.resolve(tmpdir()));
    assert.ok(path.basename(outside).startsWith('devflow-package-target-'));
    await rm(outside, { recursive: true, force: true });
  }
});
