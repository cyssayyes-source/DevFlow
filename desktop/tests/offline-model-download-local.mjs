import assert from 'node:assert/strict';
import { mkdtemp, readdir, rm, readFile } from 'node:fs/promises';
import { createReadStream } from 'node:fs';
import { Readable } from 'node:stream';
import path from 'node:path';
import { tmpdir } from 'node:os';
import { OfflineModelDownload } from '../dist/electron/main/offlineModelDownload.js';
import { offlineModelManifest, offlineModelBytes } from '../dist/electron/main/offlineModel.generated.js';
const source = process.argv[2];
if (!source || !path.isAbsolute(source)) throw new Error('Existing pinned model required');
const parent = await mkdtemp(path.join(tmpdir(), 'devflow-model-install-')), root = path.join(parent, 'models');
const calls = [], phases = []; let accepted;
const fetch = async (url, init) => {
  const target = new URL(url), name = path.basename(target.pathname);
  assert.ok(Object.hasOwn(offlineModelManifest.files, name));
  assert.equal(init.credentials, 'omit');
  calls.push(url);
  return new Response(Readable.toWeb(createReadStream(path.join(source, name), { highWaterMark: 256 * 1024 })),
    { headers: { 'content-length': String(offlineModelManifest.files[name][0]) } });
};
try {
  await new OfflineModelDownload(root, fetch).install({ signal: new AbortController().signal, phase: (phase) => phases.push(phase), progress() {},
    async accept(value) {
      assert.equal((await readdir(root)).length, 1); assert.ok(path.basename(value.directory).startsWith('model-'));
      accepted = value;
    } });
  assert.equal(accepted.bytes, offlineModelBytes); assert.equal(calls.length, 6);
  assert.deepEqual(phases, ['downloading', 'checking', 'installing']);
  assert.equal((await readFile(path.join(accepted.directory, 'config.json'))).length, 673);
  // A failed metadata commit must remove only its newly installed directory and preserve the first install.
  await assert.rejects(new OfflineModelDownload(root, fetch).install({ signal: new AbortController().signal, phase() {}, progress() {},
    async accept() { throw new Error('Injected metadata failure'); } }), { code: 'OFFLINE_MODEL_DOWNLOAD_FAILED' });
  assert.deepEqual(await readdir(root), [path.basename(accepted.directory)]);
  console.log(`Installed ${offlineModelBytes} pinned bytes through six streamed responses; atomic publication and failed metadata rollback passed. Network: false.`);
} finally { assert.equal(path.dirname(parent), path.resolve(tmpdir())); await rm(parent, { recursive: true, force: true }); }
