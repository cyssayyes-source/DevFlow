import assert from 'node:assert/strict';
import { test } from 'node:test';
import { randomUUID } from 'node:crypto';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { OfflineModelSettings, offlineModelPreferences } from '../dist/electron/main/offlineModelSettings.js';
import { OfflineModelSelection, OfflineModelError } from '../dist/electron/main/offlineModel.js';
import { OfflineModelIpc } from '../dist/electron/main/offlineModelIpc.js';
import { offlineModelSource } from '../dist/electron/main/offlineModel.generated.js';

const gate = () => { let resolve; const promise = new Promise((yes) => { resolve = yes; }); return { promise, resolve }; };
const modelPath = path.resolve('test-owned-model');
const fact = (directory = modelPath) => ({ directory, manifestSha256: offlineModelSource.sha256,
  verifiedAt: '2026-12-08T00:00:00.000Z', bytes: 252139978, files: 6 });
const record = () => ({ id: randomUUID(), directory: modelPath, manifestSha256: offlineModelSource.sha256, verifiedAt: fact().verifiedAt });
const picker = async () => ({ canceled: false, filePaths: [modelPath] });
function memory(entries = []) { return { entries, reads: 0, writes: 0,
  async load() { this.reads++; return this.entries; }, async save(value) { this.writes++; this.entries = value; } }; }
const owner = (preferences, verify = async (directory) => fact(directory)) =>
  new OfflineModelSettings(preferences, () => new OfflineModelSelection({ verify }));

test('restart reads only saved metadata and explicit verify retains original saved path/id', async () => {
  const saved = record(), storage = memory([saved]); let reads = 0;
  const settings = owner(storage, async (directory) => { reads++; assert.equal(directory, saved.directory); return fact(directory); });
  await Promise.all([settings.initialize(), settings.initialize()]);
  assert.equal(storage.reads, 1); assert.equal(reads, 0);
  assert.equal(settings.state.selection.verification, 'unverified');
  assert.equal(settings.state.runtimeAvailable, false);
  const revision = settings.state.revision; assert.equal(settings.state.revision, revision);
  await settings.verify(() => true);
  assert.equal(reads, 1); assert.equal(settings.state.selection.id, saved.id);
  assert.equal(settings.state.selection.verification, 'verified');
  const restarted = owner(storage, async () => { throw new Error('No startup read'); });
  await restarted.initialize(); assert.equal(restarted.state.selection.verification, 'unverified');
  await settings.close(); await restarted.close();
});

test('failed replacement save retains previous persisted selection', async () => {
  const saved = record(), storage = memory([saved]);
  storage.save = async () => { throw new Error('PRIVATE_PATH_SECRET'); };
  const settings = owner(storage); await settings.select(picker, () => true);
  assert.equal(settings.state.selection.id, saved.id);
  assert.equal(settings.state.selection.verification, 'unverified');
  assert.equal(settings.state.errorCode, 'OFFLINE_MODEL_STORAGE_FAILED');
  assert.deepEqual(storage.entries, [saved]);
  assert.equal(JSON.stringify(settings.state).includes('PRIVATE_PATH_SECRET'), false);
  await settings.close();
});

test('cancel joins verifier, prevents saving and preserves old selection', async () => {
  const entered = gate(), release = gate(), storage = memory([record()]); let signal;
  const settings = owner(storage, async (directory, options) => { signal = options.signal; entered.resolve(); await release.promise; return fact(directory); });
  const pending = settings.select(picker, () => true); await entered.promise;
  const id = settings.state.operationId;
  await settings.cancel(randomUUID()); assert.equal(signal.aborted, false);
  let finished = false; const cancelled = settings.cancel(id).then(() => { finished = true; });
  await Promise.resolve(); assert.equal(signal.aborted, true); assert.equal(finished, false);
  await assert.rejects(settings.select(picker, () => true), { code: 'OFFLINE_MODEL_BUSY' });
  release.resolve(); await pending; await cancelled;
  assert.equal(storage.writes, 0); assert.equal(settings.state.errorCode, 'OFFLINE_MODEL_CANCELLED');
  await settings.close();
});

test('save is retained through close, and forget removes metadata without reading or deleting model', async () => {
  const entered = gate(), release = gate(), storage = memory();
  storage.save = async (entries) => { entered.resolve(); await release.promise; storage.entries = entries; };
  const settings = owner(storage), pending = settings.select(picker, () => true); await entered.promise;
  assert.equal(settings.state.phase, 'saving');
  let closed = false; const closing = settings.close().then(() => { closed = true; });
  await Promise.resolve(); assert.equal(closed, false); release.resolve(); await pending; await closing;
  assert.equal(storage.entries.length, 1); assert.equal(settings.state.phase, 'closed');
  const next = owner(storage, async () => { throw new Error('Must not read model'); });
  await next.forget(() => true); assert.deepEqual(storage.entries, []); assert.equal(next.state.selection, null);
  await next.close();
});

test('reverify failure invalidates saved observation; corrupt metadata requires explicit forget', async () => {
  const settings = owner(memory([record()]), async () => { throw new OfflineModelError('OFFLINE_MODEL_MISMATCH'); });
  await settings.verify(() => true); assert.equal(settings.state.selection.verification, 'failed'); await settings.close();
  const corrupt = memory([{ ...record(), verification: 'verified' }]), broken = owner(corrupt);
  await broken.initialize(); assert.equal(broken.state.errorCode, 'OFFLINE_MODEL_STORAGE_FAILED');
  await assert.rejects(broken.select(picker, () => true), /OFFLINE_MODEL_STORAGE_FAILED/);
  await broken.forget(() => true); await broken.select(picker, () => true);
  assert.equal(broken.state.selection.verification, 'verified'); await broken.close();
});

test('encrypted bounded journal persists exactly one metadata record and rejects malformed snapshots', async () => {
  const directory = await mkdtemp(path.join(tmpdir(), 'devflow-offline-preferences-'));
  const safeStorage = { isEncryptionAvailable: () => true, encryptString: (text) => Buffer.from(text).map((byte) => byte ^ 91),
    decryptString: (bytes) => Buffer.from(bytes).map((byte) => byte ^ 91).toString() };
  try {
    const journal = offlineModelPreferences(directory, safeStorage), saved = record();
    assert.deepEqual(await journal.load(), []); await journal.save([saved]);
    assert.equal((await readFile(path.join(directory, 'offline-model.bin'))).includes(Buffer.from(modelPath)), false);
    assert.deepEqual(await offlineModelPreferences(directory, safeStorage).load(), [saved]);
    assert.throws(() => journal.save([saved, saved]), /OFFLINE_MODEL_STORAGE_FAILED/);
    await writeFile(path.join(directory, 'offline-model.bin'), safeStorage.encryptString('{"version":1,"entries":[{"bad":1}]}'));
    await assert.rejects(journal.load(), /OFFLINE_MODEL_STORAGE_FAILED/);
  } finally { await rm(directory, { recursive: true, force: true }); }
});

function ipcFixture(verify) {
  const handlers = new Map(), storage = memory(), settings = owner(storage, verify);
  const good = {}, other = {}, selected = gate(); let dismissed = 0;
  const ipc = new OfflineModelIpc({ handle: (name, handler) => handlers.set(name, handler), removeHandler: (name) => handlers.delete(name) },
    (event) => event === good, settings, { open: () => selected.promise, dismiss: () => { dismissed++; selected.resolve({ canceled: true, filePaths: [] }); } });
  const call = (name, ...args) => handlers.get(`offline-model:${name}`)(good, ...args);
  return { handlers, storage, settings, good, other, selected, ipc, call, dismissed: () => dismissed };
}
test('IPC refuses foreign sender, paths, extra arguments and malformed operation IDs before work', async () => {
  const f = ipcFixture();
  assert.equal((await f.handlers.get('offline-model:select')(f.other, 'directory')).ok, false);
  for (const [name, args] of [['state', [modelPath]], ['select', [modelPath]], ['select', ['directory', modelPath]], ['verify', [modelPath]], ['cancel', ['fake']]]) {
    assert.equal((await f.call(name, ...args)).code, 'OFFLINE_MODEL_INVALID_REQUEST');
  }
  assert.equal(f.storage.reads, 0); await f.ipc.close();
});
test('IPC navigation dismisses original picker and rejects late selection without verification', async () => {
  let reads = 0; const f = ipcFixture(async () => { reads++; return fact(); });
  const pending = f.call('select', 'directory');
  while (f.settings.state.phase !== 'selecting') await new Promise((resolve) => setImmediate(resolve));
  f.ipc.resetRenderer(); assert.equal((await pending).code, 'OFFLINE_MODEL_CANCELLED');
  assert.equal(reads, 0); assert.equal(f.storage.writes, 0); await f.ipc.close();
  assert.equal(f.handlers.size, 0);
});
test('IPC close dismisses dialog, drains original task and has no late metadata commit', async () => {
  const f = ipcFixture(); const pending = f.call('select', 'weight_file');
  while (f.settings.state.phase !== 'selecting') await new Promise((resolve) => setImmediate(resolve));
  await f.ipc.close(); assert.equal((await pending).ok, false);
  assert.equal(f.storage.writes, 0); assert.equal(f.settings.state.phase, 'closed'); assert.ok(f.dismissed() > 0);
});

test('navigation while metadata loads prevents every later picker or forget write', async () => {
  for (const operation of ['select', 'forget']) {
    const entered = gate(), release = gate(), storage = memory([record()]); let current = true, dialogs = 0;
    storage.load = async () => { entered.resolve(); await release.promise; return storage.entries; };
    const settings = owner(storage);
    const pending = operation === 'select' ? settings.select(async () => { dialogs++; return picker(); }, () => current)
      : settings.forget(() => current);
    const rejected = assert.rejects(pending, { code: 'OFFLINE_MODEL_CANCELLED' });
    await entered.promise; current = false; release.resolve(); await rejected;
    assert.equal(dialogs, 0); assert.equal(storage.writes, 0); await settings.close();
  }
});

test('close joins original forget save and does not expose idle while committing', async () => {
  const entered = gate(), release = gate(), storage = memory([record()]);
  storage.save = async (entries) => { entered.resolve(); await release.promise; storage.entries = entries; };
  const settings = owner(storage), forgetting = settings.forget(() => true);
  await entered.promise; assert.equal(settings.state.phase, 'saving');
  let closed = false; const closing = settings.close().then(() => { closed = true; });
  await Promise.resolve(); assert.equal(closed, false); release.resolve();
  await forgetting; await closing;
  assert.deepEqual(storage.entries, []); assert.equal(settings.state.phase, 'closed');
});
