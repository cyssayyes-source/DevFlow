import { randomUUID } from 'node:crypto';
import { constants } from 'node:fs';
import { lstat, mkdir, open, rename, unlink } from 'node:fs/promises';
import { isAbsolute, join } from 'node:path';
import type { ProviderSecretStorage } from '../providerCredentials.js';
import { decodeContractJson } from './contractJson.js';
import { GenerationError } from './generationCodec.js';
import { canonicalLifecycleJson } from './lifecycleCodec.js';

const MAX_BYTES = 8 * 1024 * 1024;

/** Bounded encrypted snapshots with serialized, atomic replacement of the original file. */
export class EncryptedGenerationJournal<T> {
  #pending: Promise<unknown> = Promise.resolve();
  constructor(private readonly directory: string, private readonly filename: string,
    private readonly storage: ProviderSecretStorage, private readonly validate: (input: unknown) => readonly T[],
    private readonly errorCode: string) {
    if (!isAbsolute(directory) || !/^[a-z-]+\.bin$/.test(filename)) this.fail();
  }
  private fail(): never { throw new GenerationError(this.errorCode); }
  private serial<R>(operation: () => Promise<R>): Promise<R> {
    const result = this.#pending.then(operation, operation);
    this.#pending = result.then(() => undefined, () => undefined);
    return result;
  }
  private async ready(): Promise<void> {
    if (!this.storage.isEncryptionAvailable() || this.storage.getSelectedStorageBackend?.() === 'basic_text') this.fail();
    await mkdir(this.directory, { recursive: true, mode: 0o700 });
    const info = await lstat(this.directory);
    if (!info.isDirectory() || info.isSymbolicLink() || (process.platform !== 'win32' && (info.mode & 0o077))) this.fail();
  }
  load(): Promise<readonly T[]> {
    return this.serial(async () => {
      try {
        await this.ready();
        const path = join(this.directory, this.filename);
        const info = await lstat(path).catch((error: NodeJS.ErrnoException) => {
          if (error.code === 'ENOENT') return null;
          throw error;
        });
        if (!info) return [];
        if (!info.isFile() || info.isSymbolicLink() || info.nlink !== 1 || info.size > MAX_BYTES + 65_536
          || (process.platform !== 'win32' && (info.mode & 0o077))) this.fail();
        const handle = await open(path, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0));
        try {
          const opened = await handle.stat();
          if (!opened.isFile() || opened.nlink !== 1 || opened.dev !== info.dev || opened.ino !== info.ino
            || opened.size > MAX_BYTES + 65_536) this.fail();
          const bytes = Buffer.alloc(MAX_BYTES + 65_537);
          let length = 0;
          while (length < bytes.length) {
            const chunk = await handle.read(bytes, length, bytes.length - length, null);
            if (!chunk.bytesRead) break;
            length += chunk.bytesRead;
          }
          if (!length || length === bytes.length) this.fail();
          const document = decodeContractJson(this.storage.decryptString(bytes.subarray(0, length)), {
            integerNumbersOnly: true, limits: { maxBytes: MAX_BYTES, maxDepth: 64, maxNodes: 500_000 } });
          if (!document || typeof document !== 'object' || Array.isArray(document)
            || Object.keys(document).length !== 2 || !Object.hasOwn(document, 'entries')
            || !Object.hasOwn(document, 'version') || (document as { version: unknown }).version !== 1) this.fail();
          return this.validate((document as { entries: unknown }).entries);
        } finally { await handle.close(); }
      } catch { return this.fail(); }
    });
  }
  save(input: readonly T[]): Promise<void> {
    const entries = this.validate(input);
    const document = canonicalLifecycleJson({ version: 1, entries });
    if (Buffer.byteLength(document) > MAX_BYTES) this.fail();
    return this.serial(async () => {
      let temporary: string | undefined;
      try {
        await this.ready();
        const encrypted = this.storage.encryptString(document);
        if (!Buffer.isBuffer(encrypted) || !encrypted.length || encrypted.length > MAX_BYTES + 65_536) this.fail();
        temporary = join(this.directory, `${randomUUID()}.tmp`);
        const handle = await open(temporary, 'wx', 0o600);
        try { await handle.writeFile(encrypted); await handle.sync(); }
        finally { await handle.close(); }
        await rename(temporary, join(this.directory, this.filename));
        temporary = undefined;
      } catch { this.fail(); }
      finally { if (temporary) await unlink(temporary).catch(() => undefined); }
    });
  }
}
