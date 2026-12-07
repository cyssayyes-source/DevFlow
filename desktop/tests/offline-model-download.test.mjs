import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mkdtemp, readdir, rm, writeFile, symlink, mkdir } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { OfflineModelDownload } from '../dist/electron/main/offlineModelDownload.js';
import { OfflineModelSettings } from '../dist/electron/main/offlineModelSettings.js';
import { OfflineModelIpc } from '../dist/electron/main/offlineModelIpc.js';
import { offlineModelSource } from '../dist/electron/main/offlineModel.generated.js';
const gate = () => { let resolve; const promise = new Promise((yes) => { resolve = yes; }); return { promise, resolve }; };
const options = (signal = new AbortController().signal) => ({ signal, phase() {}, progress() {}, async accept() { throw new Error('Must not publish'); } });
async function fixture(run) {
  const directory = await mkdtemp(path.join(tmpdir(), 'devflow-model-download-'));
  try { await run(directory, path.join(directory, 'models')); }
  finally { assert.equal(path.dirname(directory), path.resolve(tmpdir())); await rm(directory, { recursive: true, force: true }); }
}

test('cancel before starting has no filesystem or network side effects', async () => fixture(async (parent, root) => {
  const abort = new AbortController(); abort.abort();
  const download = new OfflineModelDownload(root, async () => { throw new Error('No fetch'); });
  await assert.rejects(download.install(options(abort.signal)), { code: 'OFFLINE_MODEL_CANCELLED' });
  assert.deepEqual(await readdir(parent), []);
}));

test('only pinned URL and uncredentialed GET options reach transport; unexpected redirects stop before another call', async () => fixture(async (_parent, root) => {
  for (const location of ['http://huggingface.co/file', 'https://attacker.example/file', 'https://huggingface.co.attacker.example/file',
    'https://user:secret@huggingface.co/file', 'https://huggingface.co:444/file', 'file:///C:/private']) {
    let calls = 0, cancelled = 0;
    const download = new OfflineModelDownload(root, async (url, init) => {
      calls++;
      assert.match(url, /^https:\/\/huggingface.co\/Qdrant\/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q\/resolve\/faf4aa4225822f3bc6376869cb1164e8e3feedd0\/config.json\?download=true$/);
      assert.equal(init.method, 'GET'); assert.equal(init.credentials, 'omit'); assert.equal(init.redirect, 'manual');
      assert.equal(Object.hasOwn(init.headers, 'Authorization'), false);
      return new Response(new ReadableStream({ cancel() { cancelled++; } }), { status: 302, headers: { location } });
    });
    await assert.rejects(download.install(options()), { code: 'OFFLINE_MODEL_DOWNLOAD_FAILED' });
    assert.equal(calls, 1); assert.equal(cancelled, 1); assert.deepEqual(await readdir(root), []);
  }
}));

test('redirect count, HTTP failure, content length, encoding, truncation, extra bytes and digest are bounded refusals', async () => fixture(async (_parent, root) => {
  for (const make of [() => new Response(null, { status: 503 }), () => new Response('x', { headers: { 'content-length': '9999' } }),
    () => new Response('x', { headers: { 'content-encoding': 'gzip' } }), () => new Response('x'),
    () => new Response(new Uint8Array(674)), () => new Response(new Uint8Array(673))]) {
    await assert.rejects(new OfflineModelDownload(root, async () => make()).install(options()), (error) =>
      ['OFFLINE_MODEL_DOWNLOAD_FAILED', 'OFFLINE_MODEL_MISMATCH'].includes(error.code));
    assert.deepEqual(await readdir(root), []);
  }
  let calls = 0;
  await assert.rejects(new OfflineModelDownload(root, async () => { calls++; return new Response(null, { status: 302, headers: { location: '/redirect' } }); })
    .install(options()), { code: 'OFFLINE_MODEL_DOWNLOAD_FAILED' });
  assert.equal(calls, 6); assert.deepEqual(await readdir(root), []);
}));

test('cancel and idle timeout abort a pending body read and remove the partial stage', async () => fixture(async (_parent, root) => {
  for (const timeout of [false, true]) {
    const entered = gate(), release = gate(), cancelled = gate(), abort = new AbortController();
    const download = new OfflineModelDownload(root, async (_url, init) => new Response(new ReadableStream({
      start(controller) { init.signal.addEventListener('abort', () => { controller.close(); cancelled.resolve(); }, { once: true }); },
      pull() { entered.resolve(); }, cancel() { return release.promise; },
    })), 2000, timeout ? 20 : 2000);
    let settled = false;
    const pending = download.install(options(abort.signal)).finally(() => { settled = true; });
    const rejected = assert.rejects(pending, { code: timeout ? 'OFFLINE_MODEL_TIMEOUT' : 'OFFLINE_MODEL_CANCELLED' });
    await entered.promise;
    if (!timeout) abort.abort();
    await cancelled.promise;
    // A closed stream has no remaining underlying body resource; completion can proceed.
    release.resolve(); await rejected; assert.equal(settled, true); assert.deepEqual(await readdir(root), []);
  }
}));

test('cancellation remains pending while original response body cancel is still draining', async () => fixture(async (_parent, root) => {
  const entered = gate(), release = gate(), abort = new AbortController();
  const download = new OfflineModelDownload(root, async () => new Response(new ReadableStream({
    cancel() { entered.resolve(); return release.promise; },
  }), { status: 503 }));
  let settled = false;
  const pending = download.install(options(abort.signal)).finally(() => { settled = true; });
  const rejected = assert.rejects(pending, { code: 'OFFLINE_MODEL_CANCELLED' });
  await entered.promise; abort.abort(); await new Promise((resolve) => setImmediate(resolve));
  assert.equal(settled, false); assert.equal((await readdir(root)).length, 1);
  release.resolve(); await rejected; assert.deepEqual(await readdir(root), []);
}));

test('unexpected stage files block cleanup; non-owned content is preserved', async () => fixture(async (_parent, root) => {
  let stage;
  const download = new OfflineModelDownload(root, async () => {
    stage = path.join(root, (await readdir(root))[0]);
    await writeFile(path.join(stage, 'do-not-delete.txt'), 'original');
    throw new Error('Network failed');
  });
  await assert.rejects(download.install(options()), { code: 'OFFLINE_MODEL_CLEANUP_FAILED' });
  assert.deepEqual(await readdir(stage), ['do-not-delete.txt']);
}));

test('linked model destination is refused and its target is untouched', async () => fixture(async (parent, root) => {
  const target = path.join(parent, 'other'); await mkdir(target); await writeFile(path.join(target, 'original'), 'unchanged');
  await symlink(target, root, process.platform === 'win32' ? 'junction' : 'dir');
  try {
    await assert.rejects(new OfflineModelDownload(root, async () => { throw new Error('Must not fetch'); }).install(options()), { code: 'OFFLINE_MODEL_CHANGED' });
    assert.deepEqual(await readdir(target), ['original']);
  } finally { await rm(root); }
}));

test('settings require exact manifest, preserve prior selection and join cancelled installation', async () => {
  const saved = { id: '11111111-1111-4111-8111-111111111111', directory: path.resolve('old-model'),
    verifiedAt: '2026-12-08T00:00:00.000Z', manifestSha256: offlineModelSource.sha256 };
  let entries = [saved], writes = 0, sends = 0;
  const entered = gate(), release = gate(); let signal;
  const settings = new OfflineModelSettings({ load: async () => entries, save: async (value) => { writes++; entries = value; } }, undefined, {
    async install(options) { sends++; signal = options.signal; entered.resolve(); await release.promise; await options.accept({ ...saved, bytes: 252139978, files: 6 }); },
  });
  await assert.rejects(settings.download('b'.repeat(64), () => true), { code: 'OFFLINE_MODEL_INVALID_SELECTION' });
  assert.equal(sends, 0);
  const pending = settings.download(offlineModelSource.sha256, () => true); await entered.promise;
  const cancel = settings.cancel(settings.state.operationId); assert.equal(signal.aborted, true);
  await assert.rejects(settings.download(offlineModelSource.sha256, () => true), { code: 'OFFLINE_MODEL_BUSY' });
  release.resolve(); await cancel; await pending;
  assert.equal(writes, 0); assert.equal(settings.state.selection.id, saved.id); assert.equal(settings.state.runtimeAvailable, false);
  await settings.close();
});

test('download IPC refuses URLs, extra fields and foreign documents without network', async () => {
  const handlers = new Map(), good = {}; let sends = 0;
  const settings = new OfflineModelSettings({ load: async () => [], save: async () => {} }, undefined, { async install() { sends++; } });
  const ipc = new OfflineModelIpc({ handle: (name, fn) => handlers.set(name, fn), removeHandler: (name) => handlers.delete(name) },
    (event) => event === good, settings, { open: async () => ({ canceled: true, filePaths: [] }), dismiss() {} });
  const invoke = handlers.get('offline-model:download');
  for (const args of [[], ['https://example.com'], [{ url: 'https://example.com' }], [offlineModelSource.sha256, 'extra']]) {
    assert.equal((await invoke(good, ...args)).code, 'OFFLINE_MODEL_INVALID_REQUEST');
  }
  assert.equal((await invoke({}, offlineModelSource.sha256)).ok, false);
  assert.equal(sends, 0); await ipc.close();
});

test('close during downloaded metadata commit joins original save and retains installed selection', async () => {
  const entered = gate(), release = gate(); let entries = [], accepted = false;
  const settings = new OfflineModelSettings({ load: async () => [], save: async (value) => {
    entered.resolve(); await release.promise; entries = value;
  } }, undefined, { async install(options) {
    await options.accept({ directory: path.resolve('installed-model'), verifiedAt: '2026-12-08T00:00:00.000Z',
      manifestSha256: offlineModelSource.sha256, bytes: 252139978, files: 6 }); accepted = true;
  } });
  const pending = settings.download(offlineModelSource.sha256, () => true); await entered.promise;
  assert.equal(settings.state.phase, 'saving');
  let closed = false; const closing = settings.close().then(() => { closed = true; });
  await new Promise((resolve) => setImmediate(resolve)); assert.equal(closed, false);
  release.resolve(); await pending; await closing;
  assert.equal(accepted, true); assert.equal(entries.length, 1); assert.equal(settings.state.phase, 'closed');
});
