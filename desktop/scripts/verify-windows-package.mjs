import { createHash } from 'node:crypto';
import { lstat, open, readdir, realpath } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseTree } from 'jsonc-parser';

const digest = (bytes) => createHash('sha256').update(bytes).digest('hex');
const sha256 = (value) => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const version = (value) => typeof value === 'string' && /^\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?$/.test(value);
const requireValue = (condition, message) => { if (!condition) throw new Error(`Invalid Windows package: ${message}`); };
const exact = (value, keys) => value && typeof value === 'object' && !Array.isArray(value)
  && Object.keys(value).sort().join() === keys.sort().join();
const identity = (before, after) => before.dev === after.dev && before.ino === after.ino
  && before.size === after.size && before.mtimeMs === after.mtimeMs && before.ctimeMs === after.ctimeMs;

function strictJson(bytes) {
  const errors = [];
  const tree = parseTree(new TextDecoder('utf-8', { fatal: true }).decode(bytes), errors,
    { allowTrailingComma: false, disallowComments: true });
  requireValue(tree && errors.length === 0, 'malformed manifest JSON');
  function value(node) {
    if (node.type === 'object') {
      const result = Object.create(null);
      for (const property of node.children ?? []) {
        const [key, item] = property.children;
        requireValue(!Object.hasOwn(result, key.value), 'duplicate manifest field');
        result[key.value] = value(item);
      }
      return result;
    }
    if (node.type === 'array') return (node.children ?? []).map(value);
    return node.value;
  }
  return value(tree);
}

async function readFile(file, maximum, hashOnly = false) {
  const original = await lstat(file);
  requireValue(original.isFile() && !original.isSymbolicLink() && original.nlink === 1 && original.size <= maximum, 'invalid file');
  const handle = await open(file, 'r');
  try {
    requireValue(identity(original, await handle.stat()), 'file changed before read');
    let result;
    if (hashOnly) {
      const hash = createHash('sha256');
      for await (const chunk of handle.createReadStream({ autoClose: false })) hash.update(chunk);
      result = hash.digest('hex');
    } else result = await handle.readFile();
    requireValue(identity(original, await handle.stat()) && identity(original, await lstat(file)), 'file changed during read');
    return { result, size: original.size };
  } finally { await handle.close(); }
}

function packagePath(value) {
  requireValue(typeof value === 'string' && value.length > 0 && value.length <= 1024, 'invalid relative path');
  const segments = value.split('/');
  requireValue(segments.every((segment) => segment && !/[<>:"\\|?*\u0000-\u001f]/.test(segment)
    && !/[. ]$/.test(segment) && !/^(?:con|prn|aux|nul|com[1-9\u00b9\u00b2\u00b3]|lpt[1-9\u00b9\u00b2\u00b3])(?:\.|$)/i.test(segment)), 'unsafe relative path');
  return value.normalize('NFC').toLowerCase();
}

/** Verifies a stable build directory, not a publisher signature or a hostile concurrent writer. */
export async function verifyWindowsPackage(directory, { expectedPayloadSha256 } = {}) {
  const root = path.resolve(directory);
  requireValue(await realpath(root) === root && (await lstat(root)).isDirectory(), 'linked package root');
  const manifestBytes = await readFile(path.join(root, 'package-manifest.json'), 8 * 1024 * 1024);
  const manifest = strictJson(manifestBytes.result);
  requireValue(exact(manifest, ['owner', 'format', 'version', 'platform', 'arch', 'electron_version', 'electron_archive_sha256',
    'signing', 'backend', 'npm_lock_sha256', 'payload_sha256', 'files']), 'manifest fields');
  requireValue(manifest.owner === 'devflow-windows-package' && manifest.format === 1 && manifest.platform === 'win32'
    && manifest.arch === 'x64' && manifest.signing === 'unsigned' && version(manifest.version) && version(manifest.electron_version)
    && sha256(manifest.electron_archive_sha256) && sha256(manifest.npm_lock_sha256) && sha256(manifest.payload_sha256), 'manifest identity');
  const backend = manifest.backend;
  requireValue(exact(backend, ['owner', 'format', 'platform', 'python_sha256', 'wheel_sha256', 'lock_sha256'])
    && backend.owner === 'devflow-desktop-runtime' && backend.format === 1 && backend.platform === 'win32'
    && [backend.python_sha256, backend.wheel_sha256, backend.lock_sha256].every(sha256), 'backend identity');
  requireValue(Array.isArray(manifest.files) && manifest.files.length > 0 && manifest.files.length <= 30_000, 'file count');
  const expected = new Map(), names = new Set();
  let total = 0;
  for (const item of manifest.files) {
    requireValue(exact(item, ['path', 'size_bytes', 'sha256']) && Number.isSafeInteger(item.size_bytes)
      && item.size_bytes >= 0 && item.size_bytes <= 2 ** 31 && sha256(item.sha256), 'file entry');
    const key = packagePath(item.path);
    requireValue(key !== 'package-manifest.json' && !names.has(key), 'duplicate relative path');
    names.add(key); expected.set(item.path, item);
    total += item.size_bytes;
    requireValue(total <= 8 * 1024 ** 3, 'payload size');
  }
  requireValue(digest(JSON.stringify(manifest.files)) === manifest.payload_sha256, 'payload digest');
  if (expectedPayloadSha256 !== undefined) requireValue(sha256(expectedPayloadSha256)
    && expectedPayloadSha256 === manifest.payload_sha256, 'unexpected payload identity');
  for (const name of ['DevFlow.exe', 'resources/app.asar', 'resources/backend-runtime/python/python.exe', 'resources/backend-runtime/build.json']) {
    requireValue(expected.has(name), `missing ${name}`);
  }
  const found = new Set();
  let entryCount = 0;
  async function inspect(relative = '', depth = 0) {
    requireValue(depth <= 64, 'directory depth');
    for (const name of await readdir(path.join(root, relative))) {
      requireValue(++entryCount <= 60_000, 'directory entry count');
      const item = relative ? `${relative}/${name}` : name;
      packagePath(item);
      const info = await lstat(path.join(root, item));
      requireValue(!info.isSymbolicLink(), 'linked payload entry');
      if (info.isDirectory()) {
        // Format 1 inventories files only; empty runtime directories have no payload bytes.
        await inspect(item, depth + 1);
      } else {
        requireValue(info.isFile() && info.nlink === 1, 'non-regular payload entry');
        if (item === 'package-manifest.json') continue;
        const entry = expected.get(item);
        requireValue(entry && info.size === entry.size_bytes, 'unlisted or resized payload file');
        const actual = await readFile(path.join(root, item), entry.size_bytes, true);
        requireValue(actual.result === entry.sha256, `file digest ${item}`);
        found.add(item);
      }
    }
  }
  await inspect();
  requireValue(found.size === expected.size, 'missing payload files');
  const runtime = strictJson((await readFile(path.join(root, 'resources/backend-runtime/build.json'), 64 * 1024)).result);
  requireValue(exact(runtime, Object.keys(backend)) && Object.keys(backend).every((key) => runtime[key] === backend[key]), 'runtime manifest mismatch');
  requireValue(expected.get('resources/backend-runtime/python/python.exe').sha256 === backend.python_sha256, 'interpreter identity');
  requireValue((await readFile(path.join(root, 'package-manifest.json'), 8 * 1024 * 1024)).result.equals(manifestBytes.result), 'manifest changed');
  return { directory: root, manifest, totalBytes: total };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  requireValue(process.argv.length === 3 || process.argv.length === 4, 'pass package directory and optional expected SHA256');
  const verified = await verifyWindowsPackage(process.argv[2], { expectedPayloadSha256: process.argv[3] });
  console.log(JSON.stringify({ directory: verified.directory, files: verified.manifest.files.length,
    bytes: verified.totalBytes, payload_sha256: verified.manifest.payload_sha256, signing: verified.manifest.signing }));
}
