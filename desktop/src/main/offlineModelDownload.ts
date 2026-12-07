import { createHash, randomUUID } from 'node:crypto';
import type { BigIntStats } from 'node:fs';
import { lstat, mkdir, open, realpath, rename, rmdir, unlink } from 'node:fs/promises';
import { dirname, isAbsolute, join, resolve } from 'node:path';
import { OfflineModelError, verifyOfflineModel, type OfflineModelProgress, type VerifiedOfflineModel } from './offlineModel.js';
import { offlineModelBytes, offlineModelManifest } from './offlineModel.generated.js';

export interface ModelDownloadOptions {
  readonly signal: AbortSignal;
  readonly progress: (value: OfflineModelProgress) => void;
  readonly phase: (value: 'downloading' | 'checking' | 'installing') => void;
  readonly accept: (model: VerifiedOfflineModel) => Promise<void>;
}
export interface ModelDownloader { install(options: ModelDownloadOptions): Promise<void> }
type Fetch = (url: string, options: RequestInit) => Promise<Response>;
interface Identity { readonly path: string; readonly info: BigIntStats }
const fail = (code: 'OFFLINE_MODEL_DOWNLOAD_FAILED' | 'OFFLINE_MODEL_CHANGED' | 'OFFLINE_MODEL_MISMATCH') => { throw new OfflineModelError(code); };
const same = (a: BigIntStats, b: BigIntStats) => a.ino !== 0n && a.ino === b.ino && a.dev === b.dev;
const check = (signal: AbortSignal) => { if (signal.aborted) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED'); };

export function allowedOfflineModelUrl(url: URL): boolean {
  return url.protocol === 'https:' && !url.username && !url.password && !url.port && !url.hash
    && (url.hostname === 'huggingface.co' || url.hostname === 'cdn-lfs.huggingface.co'
      || url.hostname === 'cdn-lfs.hf.co' || url.hostname.endsWith('.cdn.hf.co')
      || url.hostname === 'cas-bridge.xethub.hf.co');
}
async function parents(directory: string): Promise<readonly Identity[]> {
  const facts: Identity[] = [];
  for (let current = directory; ; current = dirname(current)) {
    const info = await lstat(current, { bigint: true });
    if (!info.isDirectory() || info.isSymbolicLink() || info.ino === 0n) fail('OFFLINE_MODEL_CHANGED');
    facts.push({ path: current, info });
    if (current === dirname(current)) return facts;
  }
}
async function unchanged(facts: readonly Identity[]): Promise<void> {
  for (const fact of facts) {
    const info = await lstat(fact.path, { bigint: true });
    if (!info.isDirectory() || info.isSymbolicLink() || !same(info, fact.info)) fail('OFFLINE_MODEL_CHANGED');
  }
}

/** Only the compiled manifest is downloaded. No renderer URL/path, cookies, credentials or background retry. */
export class OfflineModelDownload implements ModelDownloader {
  constructor(private readonly root: string, private readonly fetch: Fetch,
    private readonly timeoutMs = 20 * 60_000, private readonly idleMs = 30_000) {
    if (!isAbsolute(root) || !Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 20 * 60_000
      || !Number.isSafeInteger(idleMs) || idleMs < 1 || idleMs > 30_000) throw new TypeError('Invalid model download options');
  }

  async install(options: ModelDownloadOptions): Promise<void> {
    const abort = new AbortController();
    let timedOut = false;
    const cancelled = () => abort.abort();
    options.signal.addEventListener('abort', cancelled, { once: true });
    if (options.signal.aborted) abort.abort();
    const timeout = () => { timedOut = true; abort.abort(); };
    const timer = setTimeout(timeout, this.timeoutMs);
    let idle: ReturnType<typeof setTimeout> | undefined;
    const activity = () => { clearTimeout(idle); idle = setTimeout(timeout, this.idleMs); };
    let directory: string | undefined, directoryInfo: BigIntStats | undefined;
    let ancestors: readonly Identity[] = [], accepted = false;
    const files: Identity[] = [];
    try {
      check(abort.signal);
      await parents(dirname(resolve(this.root)));
      await mkdir(this.root, { recursive: false, mode: 0o700 }).catch((error: NodeJS.ErrnoException) => {
        if (error.code !== 'EEXIST') throw error;
      });
      ancestors = await parents(resolve(this.root));
      const base = await realpath(this.root);
      directory = join(base, `.download-${randomUUID()}`);
      await mkdir(directory, { mode: 0o700 });
      directoryInfo = await lstat(directory, { bigint: true });
      const entries = Object.entries(offlineModelManifest.files);
      let received = 0;
      options.phase('downloading');
      for (const [name, [size, digest]] of entries) {
        check(abort.signal);
        await unchanged([...ancestors, { path: directory, info: directoryInfo }]);
        let url = new URL(`https://huggingface.co/${offlineModelManifest.repository}/resolve/${offlineModelManifest.revision}/${name}?download=true`);
        let response: Response | undefined;
        activity();
        for (let redirects = 0; redirects <= 5; redirects++) {
          check(abort.signal);
          if (!allowedOfflineModelUrl(url)) fail('OFFLINE_MODEL_DOWNLOAD_FAILED');
          response = await this.fetch(url.href, { method: 'GET', redirect: 'manual', credentials: 'omit',
            cache: 'no-store', referrerPolicy: 'no-referrer', headers: { Accept: 'application/octet-stream', 'Accept-Encoding': 'identity' }, signal: abort.signal });
          if (abort.signal.aborted) { await response.body?.cancel(); check(abort.signal); }
          if (![301, 302, 303, 307, 308].includes(response.status)) break;
          const location = response.headers.get('location');
          await response.body?.cancel(); response = undefined;
          if (!location || redirects === 5) fail('OFFLINE_MODEL_DOWNLOAD_FAILED');
          url = new URL(location!, url);
        }
        if (!response || response.status !== 200 || !response.body) {
          await response?.body?.cancel(); fail('OFFLINE_MODEL_DOWNLOAD_FAILED');
        }
        const body = response!.body!;
        const length = response!.headers.get('content-length'), encoding = response!.headers.get('content-encoding');
        if ((length !== null && (!/^\d+$/.test(length) || Number(length) !== size)) || (encoding && encoding !== 'identity')) {
          await body.cancel(); fail('OFFLINE_MODEL_MISMATCH');
        }
        let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
        try {
          await unchanged([...ancestors, { path: directory, info: directoryInfo }]);
          const path = join(directory, name), handle = await open(path, 'wx', 0o600);
          try {
            const info = await handle.stat({ bigint: true });
            files.push({ path: name, info });
            if (!info.isFile() || info.nlink !== 1n || info.ino === 0n) fail('OFFLINE_MODEL_CHANGED');
            reader = body.getReader();
            const hash = createHash('sha256'); let count = 0;
            options.progress(Object.freeze({ checkedBytes: received, totalBytes: offlineModelBytes, completedFiles: files.length - 1, totalFiles: entries.length, file: name }));
            while (true) {
              activity();
              const chunk = await reader.read();
              check(abort.signal);
              if (chunk.done) break;
              if (!chunk.value.length) continue;
              if (count + chunk.value.byteLength > size) fail('OFFLINE_MODEL_MISMATCH');
              await unchanged([...ancestors, { path: directory, info: directoryInfo }]);
              hash.update(chunk.value);
              let offset = 0;
              while (offset < chunk.value.length) {
                check(abort.signal);
                const written = await handle.write(chunk.value, offset, chunk.value.length - offset, count + offset);
                if (!written.bytesWritten) fail('OFFLINE_MODEL_DOWNLOAD_FAILED');
                offset += written.bytesWritten;
              }
              count += chunk.value.length; received += chunk.value.length;
              options.progress(Object.freeze({ checkedBytes: received, totalBytes: offlineModelBytes, completedFiles: files.length - 1, totalFiles: entries.length, file: name }));
            }
            if (count !== size || hash.digest('hex') !== digest) fail('OFFLINE_MODEL_MISMATCH');
            await handle.sync();
            const named = await lstat(path, { bigint: true });
            if (!same(named, info) || !named.isFile() || named.isSymbolicLink() || named.nlink !== 1n || named.size !== BigInt(size)) fail('OFFLINE_MODEL_CHANGED');
          } finally { await handle.close(); }
        } finally {
          if (reader) { try { await reader.cancel(); } finally { reader.releaseLock(); } }
          else await body.cancel();
          clearTimeout(idle);
        }
      }
      check(abort.signal);
      options.phase('checking');
      await verifyOfflineModel(directory, { signal: abort.signal, progress: options.progress });
      check(abort.signal);
      await unchanged([...ancestors, { path: directory, info: directoryInfo }]);
      options.phase('installing');
      const destination = join(base, `model-${offlineModelManifest.revision}-${randomUUID()}`);
      await rename(directory, destination);
      directory = destination;
      await unchanged([...ancestors, { path: directory, info: directoryInfo }]);
      const model = await verifyOfflineModel(directory, { signal: abort.signal });
      check(abort.signal);
      clearTimeout(timer);
      await options.accept(model);
      accepted = true;
    } catch (error) {
      if (timedOut) throw new OfflineModelError('OFFLINE_MODEL_TIMEOUT');
      if (options.signal.aborted) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
      if (error instanceof OfflineModelError) throw error;
      throw new OfflineModelError('OFFLINE_MODEL_DOWNLOAD_FAILED');
    } finally {
      clearTimeout(timer); clearTimeout(idle); options.signal.removeEventListener('abort', cancelled);
      if (directory && directoryInfo && !accepted) {
        try {
          // Never recursively delete: each original identity is checked; unexpected files or path replacement stay untouched.
          await unchanged([...ancestors, { path: directory, info: directoryInfo }]);
          for (const file of files) {
            await unchanged([...ancestors, { path: directory, info: directoryInfo }]);
            const path = join(directory, file.path), named = await lstat(path, { bigint: true });
            if (!same(named, file.info) || !named.isFile() || named.isSymbolicLink() || named.nlink !== 1n) fail('OFFLINE_MODEL_CHANGED');
            await unlink(path);
          }
          await rmdir(directory);
        } catch { throw new OfflineModelError('OFFLINE_MODEL_CLEANUP_FAILED'); }
      }
    }
  }
}
