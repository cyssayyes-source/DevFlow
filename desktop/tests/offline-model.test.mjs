import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { writeFileSync } from 'node:fs';
import { link, mkdir, mkdtemp, readFile, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { OfflineModelError, OfflineModelSelection, verifyOfflineModel } from '../dist/electron/main/offlineModel.js';
import { offlineModelBytes, offlineModelManifest, offlineModelSource } from '../dist/electron/main/offlineModel.generated.js';

const desktop = path.dirname(path.dirname(fileURLToPath(import.meta.url))), root = path.dirname(desktop);
const config = Buffer.from(JSON.stringify({ _name_or_path: 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2',
  architectures: ['BertModel'], attention_probs_dropout_prob: 0.1, classifier_dropout: null, gradient_checkpointing: false,
  hidden_act: 'gelu', hidden_dropout_prob: 0.1, hidden_size: 384, initializer_range: 0.02, intermediate_size: 1536,
  layer_norm_eps: 1e-12, max_position_embeddings: 512, model_type: 'bert', num_attention_heads: 12,
  num_hidden_layers: 12, pad_token_id: 0, position_embedding_type: 'absolute', transformers_version: '4.36.2',
  type_vocab_size: 2, use_cache: true, vocab_size: 250037 }, null, 2) + '\n');
const gate = () => { let resolve; const promise = new Promise((finish) => { resolve = finish; }); return { promise, resolve }; };
const fakeModel = (directory) => ({ directory, manifestSha256: offlineModelSource.sha256,
  verifiedAt: '2026-12-08T00:00:00Z', bytes: offlineModelBytes, files: 6 });
const selection = (directory) => async () => ({ canceled: false, filePaths: [directory] });

async function fixture(t) {
  const directory = await mkdtemp(path.join(tmpdir(), 'devflow-offline-model-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  return directory;
}

test('generated model metadata is the exact six-file published backend manifest', async () => {
  execFileSync(process.execPath, [path.join(desktop, 'scripts/generate-offline-model.mjs'), '--check'], { cwd: desktop });
  const text = (await readFile(path.join(root, offlineModelSource.path), 'utf8')).replaceAll('\r\n', '\n');
  assert.equal(createHash('sha256').update(text).digest('hex'), offlineModelSource.sha256);
  assert.deepEqual(JSON.parse(text), offlineModelManifest);
  assert.equal(offlineModelBytes, 252139978);
  assert.equal(config.length, offlineModelManifest.files['config.json'][0]);
  assert.equal(createHash('sha256').update(config).digest('hex'), offlineModelManifest.files['config.json'][1]);
});

test('construction, state and cancelled native selection read no model and retain no arbitrary path', async () => {
  let reads = 0;
  const owner = new OfflineModelSelection({ verify: async () => { reads += 1; throw new Error('Unexpected read'); } });
  assert.deepEqual(owner.state, { phase: 'idle', operationId: null, selection: null, progress: null, errorCode: null });
  const result = await owner.select(async () => ({ canceled: true, filePaths: ['not-used'] }), () => true);
  assert.equal(result.phase, 'idle'); assert.equal(result.errorCode, 'OFFLINE_MODEL_CANCELLED');
  assert.equal(result.selection, null); assert.equal(reads, 0);
  await owner.close();
});

test('invalid path, missing companion, file size and digest have explicit fixed refusals', async (t) => {
  const directory = await fixture(t);
  for (const candidate of ['', 'relative/path', null, directory + '\0bad']) {
    await assert.rejects(verifyOfflineModel(candidate), { code: 'OFFLINE_MODEL_INVALID_SELECTION' });
  }
  await assert.rejects(verifyOfflineModel(directory), { code: 'OFFLINE_MODEL_NOT_READY' });
  await writeFile(path.join(directory, 'wrong.onnx'), 'x');
  await assert.rejects(verifyOfflineModel(path.join(directory, 'wrong.onnx')), { code: 'OFFLINE_MODEL_INVALID_SELECTION' });
  await writeFile(path.join(directory, 'config.json'), 'short');
  await assert.rejects(verifyOfflineModel(directory), { code: 'OFFLINE_MODEL_MISMATCH' });
  await writeFile(path.join(directory, 'config.json'), Buffer.alloc(config.length, 32));
  await assert.rejects(verifyOfflineModel(directory), { code: 'OFFLINE_MODEL_MISMATCH' });
  await writeFile(path.join(directory, 'config.json'), config);
  const progress = [];
  await assert.rejects(verifyOfflineModel(directory, { progress: (value) => progress.push(value) }), { code: 'OFFLINE_MODEL_NOT_READY' });
  assert.equal(progress.at(-1).completedFiles, 1);
  assert.equal(progress.at(-1).checkedBytes, config.length);
  assert.equal(progress.at(-1).totalBytes, offlineModelBytes);
  assert.ok(Object.isFrozen(progress.at(-1)));
});

test('original directory aliases and hard-linked companions are refused before model reads', async (t) => {
  const directory = await fixture(t), target = path.join(directory, 'target'), alias = path.join(directory, 'alias');
  await mkdir(target); await mkdir(path.join(target, 'nested'));
  await symlink(target, alias, process.platform === 'win32' ? 'junction' : 'dir');
  for (const selected of [alias, path.join(alias, 'nested')]) {
    await assert.rejects(verifyOfflineModel(selected), { code: 'OFFLINE_MODEL_MISMATCH' });
  }
  await writeFile(path.join(directory, 'original-config'), config);
  await link(path.join(directory, 'original-config'), path.join(target, 'config.json'));
  await assert.rejects(verifyOfflineModel(target), { code: 'OFFLINE_MODEL_MISMATCH' });
  assert.deepEqual(await readFile(path.join(directory, 'original-config')), config);
});

test('abort before I/O and during the original file read rejects without publishing a model', async (t) => {
  const controller = new AbortController(); controller.abort();
  await assert.rejects(verifyOfflineModel('missing', { signal: controller.signal }), { code: 'OFFLINE_MODEL_CANCELLED' });
  const directory = await fixture(t), running = new AbortController();
  await writeFile(path.join(directory, 'config.json'), config);
  await assert.rejects(verifyOfflineModel(directory, { signal: running.signal, progress(value) {
    if (value.checkedBytes) running.abort();
  } }), { code: 'OFFLINE_MODEL_CANCELLED' });
  assert.deepEqual(await readFile(path.join(directory, 'config.json')), config);
});

test('a file replaced after hashing is rejected before the next companion is read', async (t) => {
  const directory = await fixture(t), file = path.join(directory, 'config.json');
  await writeFile(file, config);
  let changed = false;
  await assert.rejects(verifyOfflineModel(directory, { progress(value) {
    if (!changed && value.checkedBytes === config.length) {
      changed = true;
      writeFileSync(file, Buffer.alloc(config.length, 32));
    }
  } }), { code: 'OFFLINE_MODEL_CHANGED' });
  assert.equal(changed, true);
});

test('only the original native selection publishes; stale dialog and late verifier cannot replace it', async () => {
  const owner = new OfflineModelSelection({ verify: async (directory) => fakeModel(directory) });
  const first = await owner.select(selection('main-selected-one'), () => true);
  assert.equal(first.phase, 'idle'); assert.equal(first.selection.directory, 'main-selected-one');
  assert.ok(Object.isFrozen(first.selection));
  const wait = gate(); let current = true;
  const second = owner.select(async () => { await wait.promise; return { canceled: false, filePaths: ['stale'] }; }, () => current);
  current = false; wait.resolve();
  assert.equal((await second).selection, first.selection);
  assert.equal(owner.state.errorCode, 'OFFLINE_MODEL_CANCELLED');
  await owner.close();
});

test('failed replacement preserves original selection and omits filesystem exception details', async () => {
  let attempt = 0;
  const owner = new OfflineModelSelection({ verify: async (directory) => {
    if (++attempt > 1) throw new Error('PRIVATE_PATH_MARKER');
    return fakeModel(directory);
  } });
  const first = await owner.select(selection('original'), () => true);
  const failed = await owner.select(selection('PRIVATE_PATH_MARKER'), () => true);
  assert.equal(failed.selection, first.selection);
  assert.equal(failed.errorCode, 'OFFLINE_MODEL_NOT_READY');
  assert.equal(JSON.stringify(failed).includes('PRIVATE_PATH_MARKER'), false);
  await owner.close();
});

test('a completed check cannot publish after its original document becomes stale', async () => {
  const entered = gate(), release = gate(); let current = true;
  const owner = new OfflineModelSelection({ verify: async (directory) => {
    entered.resolve(); await release.promise; return fakeModel(directory);
  } });
  const pending = owner.select(selection('original'), () => current);
  await entered.promise; current = false; release.resolve();
  const result = await pending;
  assert.equal(result.selection, null); assert.equal(result.errorCode, 'OFFLINE_MODEL_CANCELLED');
  await owner.close();
});

test('cancel joins the original verifier and blocks replacement until its resources finish', async () => {
  const entered = gate(), release = gate(); let originalSignal;
  const owner = new OfflineModelSelection({ verify: async (directory, { signal }) => {
    originalSignal = signal; entered.resolve(); await release.promise; return fakeModel(directory);
  } });
  const pending = owner.select(selection('original'), () => true); await entered.promise;
  const originalId = owner.state.operationId;
  assert.equal((await owner.cancel('wrong-id')).operationId, originalId);
  assert.equal(originalSignal.aborted, false);
  let finished = false;
  const cancel = owner.cancel(originalId).then(() => { finished = true; });
  await Promise.resolve();
  assert.equal(finished, false); assert.equal(originalSignal.aborted, true);
  assert.equal(owner.state.phase, 'checking');
  await assert.rejects(owner.select(selection('replacement'), () => true), { code: 'OFFLINE_MODEL_BUSY' });
  release.resolve(); await cancel;
  const result = await pending;
  assert.equal(result.errorCode, 'OFFLINE_MODEL_CANCELLED'); assert.equal(result.selection, null);
  await owner.close();
});

test('deadline signals cancellation but retains the original operation until it actually returns', async () => {
  const entered = gate(), aborted = gate(), release = gate();
  const owner = new OfflineModelSelection({ timeoutMs: 10, verify: async (directory, { signal }) => {
    signal.addEventListener('abort', () => aborted.resolve(), { once: true });
    entered.resolve(); await release.promise; return fakeModel(directory);
  } });
  const pending = owner.select(selection('original'), () => true); await entered.promise; await aborted.promise;
  assert.equal(owner.state.phase, 'checking'); assert.equal(owner.state.selection, null);
  release.resolve();
  assert.equal((await pending).errorCode, 'OFFLINE_MODEL_TIMEOUT');
  await owner.close();
});

test('close during original selection waits for dismissal and never publishes its late result', async () => {
  const entered = gate(), release = gate(); let reads = 0;
  const owner = new OfflineModelSelection({ verify: async () => { reads += 1; return fakeModel('late'); } });
  const pending = owner.select(async () => { entered.resolve(); await release.promise; return { canceled: false, filePaths: ['late'] }; }, () => true);
  await entered.promise;
  let closed = false; const close = owner.close().then(() => { closed = true; });
  await Promise.resolve(); assert.equal(closed, false);
  release.resolve(); await close; await pending;
  assert.equal(owner.state.phase, 'closed'); assert.equal(owner.state.selection, null); assert.equal(reads, 0);
  await assert.rejects(owner.select(selection('other'), () => true), { code: 'OFFLINE_MODEL_CLOSED' });
});

test('malformed dialog responses and synchronous failures retain a valid idle owner', async () => {
  const owner = new OfflineModelSelection({ verify: async () => { throw new Error('Must not read'); } });
  for (const value of [{ canceled: false, filePaths: [] }, { canceled: false, filePaths: ['a', 'b'] },
    { canceled: false, filePaths: [null] }]) {
    const result = await owner.select(async () => value, () => true);
    assert.equal(result.phase, 'idle'); assert.equal(result.errorCode, 'OFFLINE_MODEL_INVALID_SELECTION');
  }
  const result = await owner.select(() => { throw new Error('PRIVATE_PATH_MARKER'); }, () => true);
  assert.equal(result.phase, 'idle'); assert.equal(result.errorCode, 'OFFLINE_MODEL_NOT_READY');
  assert.equal(JSON.stringify(result).includes('PRIVATE_PATH_MARKER'), false);
  assert.ok(new OfflineModelError('OFFLINE_MODEL_MISMATCH') instanceof Error);
  await owner.close();
});
