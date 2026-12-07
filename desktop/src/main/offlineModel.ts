import { createHash, randomUUID } from 'node:crypto';
import { constants } from 'node:fs';
import { lstat, open, realpath } from 'node:fs/promises';
import type { BigIntStats } from 'node:fs';
import { basename, dirname, isAbsolute, join, parse, resolve } from 'node:path';
import { offlineModelBytes, offlineModelManifest, offlineModelSource } from './offlineModel.generated.js';

export interface OfflineModelProgress {
  readonly checkedBytes: number; readonly totalBytes: number;
  readonly completedFiles: number; readonly totalFiles: number; readonly file: string | null;
}
export interface VerifiedOfflineModel {
  readonly directory: string; readonly manifestSha256: string; readonly verifiedAt: string;
  readonly bytes: number; readonly files: number;
}
export type OfflineModelErrorCode = 'OFFLINE_MODEL_INVALID_SELECTION' | 'OFFLINE_MODEL_NOT_READY'
  | 'OFFLINE_MODEL_MISMATCH' | 'OFFLINE_MODEL_CHANGED' | 'OFFLINE_MODEL_CANCELLED'
  | 'OFFLINE_MODEL_TIMEOUT' | 'OFFLINE_MODEL_BUSY' | 'OFFLINE_MODEL_CLOSED'
  | 'OFFLINE_MODEL_DOWNLOAD_FAILED' | 'OFFLINE_MODEL_CLEANUP_FAILED' | 'OFFLINE_MODEL_STORAGE_FAILED';
export class OfflineModelError extends Error {
  constructor(readonly code: OfflineModelErrorCode) { super(code); this.name = 'OfflineModelError'; }
}

interface FileFact { readonly path: string; readonly info: BigIntStats }
function same(left: BigIntStats, right: BigIntStats): boolean {
  return left.dev === right.dev && left.ino === right.ino && left.size === right.size
    && left.mtimeNs === right.mtimeNs && left.ctimeNs === right.ctimeNs;
}
function ordinaryFile(info: BigIntStats, size: number): boolean {
  return info.isFile() && !info.isSymbolicLink() && info.nlink === 1n && info.ino !== 0n && info.size === BigInt(size);
}
function interrupted(signal?: AbortSignal): void {
  if (signal?.aborted) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
}

async function directories(directory: string): Promise<readonly FileFact[]> {
  const result: FileFact[] = [];
  for (let current = directory; ; current = dirname(current)) {
    const info = await lstat(current, { bigint: true });
    if (!info.isDirectory() || info.isSymbolicLink() || info.ino === 0n) throw new OfflineModelError('OFFLINE_MODEL_MISMATCH');
    result.push({ path: current, info });
    if (current === dirname(current)) break;
  }
  return result;
}
async function unchangedDirectories(facts: readonly FileFact[]): Promise<void> {
  for (const fact of facts) {
    const info = await lstat(fact.path, { bigint: true });
    // Adding an unrelated file changes a directory timestamp; only its native identity matters here.
    if (!info.isDirectory() || info.isSymbolicLink() || info.dev !== fact.info.dev || info.ino !== fact.info.ino) {
      throw new OfflineModelError('OFFLINE_MODEL_CHANGED');
    }
  }
}

/** Verify only the six pinned files. The caller must own the original native path selection. */
export async function verifyOfflineModel(selectedPath: string, options: {
  signal?: AbortSignal; progress?: (value: OfflineModelProgress) => void;
} = {}): Promise<VerifiedOfflineModel> {
  try {
    interrupted(options.signal);
    if (typeof selectedPath !== 'string' || !isAbsolute(selectedPath) || selectedPath.length > 4096 || selectedPath.includes('\0')) {
      throw new OfflineModelError('OFFLINE_MODEL_INVALID_SELECTION');
    }
    const selected = resolve(selectedPath);
    if (process.platform === 'win32' && !/^[A-Za-z]:\\$/.test(parse(selected).root)) throw new OfflineModelError('OFFLINE_MODEL_INVALID_SELECTION');
    const inputInfo = await lstat(selected, { bigint: true });
    if (inputInfo.isSymbolicLink()) throw new OfflineModelError('OFFLINE_MODEL_MISMATCH');
    let directory = selected;
    if (!inputInfo.isDirectory()) {
      if (!inputInfo.isFile() || basename(selected).toLowerCase() !== 'model_optimized.onnx') throw new OfflineModelError('OFFLINE_MODEL_INVALID_SELECTION');
      directory = dirname(selected);
    }
    const parents = await directories(directory);
    const canonical = await realpath(directory);
    const entries = Object.entries(offlineModelManifest.files);
    const facts: FileFact[] = [];
    let checkedBytes = 0;
    const progress = (completedFiles: number, file: string | null): void => {
      options.progress?.(Object.freeze({ checkedBytes, totalBytes: offlineModelBytes,
        completedFiles, totalFiles: entries.length, file }));
      interrupted(options.signal);
    };
    const buffer = Buffer.alloc(256 * 1024);
    for (const [name, [size, expectedHash]] of entries) {
      interrupted(options.signal);
      await unchangedDirectories(parents);
      const path = join(directory, name), info = await lstat(path, { bigint: true });
      if (!ordinaryFile(info, size)) throw new OfflineModelError('OFFLINE_MODEL_MISMATCH');
      const handle = await open(path, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0));
      try {
        const opened = await handle.stat({ bigint: true });
        if (!ordinaryFile(opened, size) || !same(info, opened)) throw new OfflineModelError('OFFLINE_MODEL_CHANGED');
        const digest = createHash('sha256');
        let read = 0;
        progress(facts.length, name);
        while (read < size) {
          interrupted(options.signal);
          const result = await handle.read(buffer, 0, Math.min(buffer.length, size - read), read);
          if (result.bytesRead === 0) throw new OfflineModelError('OFFLINE_MODEL_CHANGED');
          digest.update(buffer.subarray(0, result.bytesRead));
          read += result.bytesRead;
          checkedBytes += result.bytesRead;
          progress(facts.length, name);
        }
        if (digest.digest('hex') !== expectedHash) throw new OfflineModelError('OFFLINE_MODEL_MISMATCH');
        const after = await handle.stat({ bigint: true }), named = await lstat(path, { bigint: true });
        if (!ordinaryFile(after, size) || !ordinaryFile(named, size) || !same(opened, after) || !same(opened, named)) {
          throw new OfflineModelError('OFFLINE_MODEL_CHANGED');
        }
        facts.push({ path, info: after });
      } finally { await handle.close(); }
      progress(facts.length, null);
    }
    for (const fact of facts) {
      const info = await lstat(fact.path, { bigint: true });
      if (!info.isFile() || info.isSymbolicLink() || info.nlink !== 1n || !same(fact.info, info)) throw new OfflineModelError('OFFLINE_MODEL_CHANGED');
    }
    await unchangedDirectories(parents);
    if (await realpath(directory) !== canonical) throw new OfflineModelError('OFFLINE_MODEL_CHANGED');
    interrupted(options.signal);
    return Object.freeze({ directory: canonical, manifestSha256: offlineModelSource.sha256,
      verifiedAt: new Date().toISOString(), bytes: checkedBytes, files: facts.length });
  } catch (error) {
    if (error instanceof OfflineModelError) throw error;
    throw new OfflineModelError('OFFLINE_MODEL_NOT_READY');
  }
}

export interface OfflineModelSelectionState {
  readonly phase: 'idle' | 'selecting' | 'checking' | 'closed'; readonly operationId: string | null;
  readonly selection: (VerifiedOfflineModel & { readonly id: string }) | null;
  readonly progress: OfflineModelProgress | null; readonly errorCode: OfflineModelErrorCode | null;
}
interface ModelDialogResult { readonly canceled: boolean; readonly filePaths: readonly string[] }
type Verifier = typeof verifyOfflineModel;

/** Main retains the selected path; this owner has no network, inference, execution or renderer-supplied path API. */
export class OfflineModelSelection {
  #state: OfflineModelSelectionState = Object.freeze({ phase: 'idle', operationId: null, selection: null, progress: null, errorCode: null });
  #active: { readonly id: string; readonly abort: AbortController; readonly done: Promise<OfflineModelSelectionState> } | null = null;
  #closed = false;
  readonly #verify: Verifier;
  readonly #timeoutMs: number;
  constructor(options: { verify?: Verifier; timeoutMs?: number } = {}) {
    this.#verify = options.verify ?? verifyOfflineModel;
    this.#timeoutMs = options.timeoutMs ?? 30_000;
    if (!Number.isSafeInteger(this.#timeoutMs) || this.#timeoutMs < 1 || this.#timeoutMs > 120_000) throw new RangeError('Invalid verification timeout');
  }
  get state(): OfflineModelSelectionState { return this.#state; }
  #publish(change: Partial<OfflineModelSelectionState>): void { this.#state = Object.freeze({ ...this.#state, ...change }); }

  select(showDialog: () => Promise<ModelDialogResult>, isCurrent: () => boolean): Promise<OfflineModelSelectionState> {
    if (this.#closed) return Promise.reject(new OfflineModelError('OFFLINE_MODEL_CLOSED'));
    if (this.#active) return Promise.reject(new OfflineModelError('OFFLINE_MODEL_BUSY'));
    const id = randomUUID(), abort = new AbortController();
    this.#publish({ phase: 'selecting', operationId: id, progress: null, errorCode: null });
    // Defer dialog invocation until the original operation has been installed, including synchronous failures.
    const done = Promise.resolve().then(async () => {
      let timer: ReturnType<typeof setTimeout> | undefined;
      let timedOut = false;
      try {
        const result = await showDialog();
        if (abort.signal.aborted || this.#closed || !isCurrent()) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
        if (result.canceled) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
        if (!Array.isArray(result.filePaths) || result.filePaths.length !== 1 || typeof result.filePaths[0] !== 'string') throw new OfflineModelError('OFFLINE_MODEL_INVALID_SELECTION');
        const selectedPath = result.filePaths[0];
        this.#publish({ phase: 'checking' });
        timer = setTimeout(() => { timedOut = true; abort.abort(); }, this.#timeoutMs);
        const model = await this.#verify(selectedPath, { signal: abort.signal, progress: (value) => {
          if (!abort.signal.aborted && !this.#closed) this.#publish({ progress: value });
        } });
        if (abort.signal.aborted || this.#closed || !isCurrent()) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
        this.#publish({ selection: Object.freeze({ ...model, id: randomUUID() }) });
      } catch (error) {
        const code = timedOut ? 'OFFLINE_MODEL_TIMEOUT' : error instanceof OfflineModelError ? error.code : 'OFFLINE_MODEL_NOT_READY';
        this.#publish({ errorCode: code });
      } finally {
        clearTimeout(timer);
        this.#active = null;
        this.#publish({ phase: this.#closed ? 'closed' : 'idle', operationId: null });
      }
      return this.#state;
    });
    this.#active = { id, abort, done };
    return done;
  }

  async cancel(operationId: string): Promise<OfflineModelSelectionState> {
    const original = this.#active;
    if (!original || original.id !== operationId) return this.#state;
    original.abort.abort();
    await original.done;
    return this.#state;
  }
  async close(): Promise<void> {
    this.#closed = true;
    const original = this.#active;
    original?.abort.abort();
    if (original) await original.done;
    this.#publish({ phase: 'closed', operationId: null });
  }
}
