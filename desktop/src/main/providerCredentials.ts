import { randomUUID } from 'node:crypto';
import { constants } from 'node:fs';
import { lstat, mkdir, open, readdir, rename, unlink } from 'node:fs/promises';
import { isAbsolute, join } from 'node:path';
import type { ProviderCredentialRequest, ProviderCredentialResult } from '../shared/providerCredentials.js';

const MAX_FILE_BYTES = 32 * 1024;
const MAX_CREDENTIALS = 512;
const REFERENCE = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;

export interface ProviderSecretStorage {
  isEncryptionAvailable(): boolean;
  encryptString(value: string): Buffer;
  decryptString(value: Buffer): string;
  getSelectedStorageBackend?(): string;
}

type Scope = Pick<ProviderCredentialRequest, 'protocol' | 'baseUrl'>;
const failure = () => new Error('PROVIDER_CREDENTIAL_STORAGE_FAILED');

export function validProviderApiKey(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0 && value.length <= 4096 && /^[\x21-\x7e]+$/.test(value);
}

function scope(input: unknown): Scope | null {
  if (!input || typeof input !== 'object' || Array.isArray(input)) return null;
  const { protocol, baseUrl } = input as Record<string, unknown>;
  if (protocol !== 'openai-compatible' && protocol !== 'anthropic' && protocol !== 'gemini') return null;
  if (typeof baseUrl !== 'string' || !baseUrl.trim() || baseUrl.length > 2048
    || /[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(baseUrl)) return null;
  try {
    const url = new URL(baseUrl.trim());
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) return null;
    if (url.protocol !== 'https:' && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) return null;
    url.pathname = url.pathname.replace(/\/+$/, '') || '/';
    return { protocol, baseUrl: url.href };
  } catch { return null; }
}

export class ProviderCredentialVault {
  private pending: Promise<unknown> = Promise.resolve();

  constructor(private readonly directory: string, private readonly storage: ProviderSecretStorage) {
    if (!isAbsolute(directory)) throw failure();
  }

  private serialized<T>(operation: () => Promise<T>): Promise<T> {
    const result = this.pending.then(operation, operation);
    this.pending = result.then(() => undefined, () => undefined);
    return result;
  }

  private encryptionReady(): void {
    if (!this.storage.isEncryptionAvailable() || this.storage.getSelectedStorageBackend?.() === 'basic_text') throw failure();
  }

  private async requireDirectory(): Promise<void> {
    await mkdir(this.directory, { recursive: true, mode: 0o700 });
    const info = await lstat(this.directory);
    if (!info.isDirectory() || info.isSymbolicLink() || (process.platform !== 'win32' && (info.mode & 0o077))) throw failure();
  }

  save(input: unknown): Promise<ProviderCredentialResult> {
    const binding = scope(input);
    const value = input as Partial<ProviderCredentialRequest> | null;
    if (!binding || !value || Object.keys(value).some((key) => !['protocol', 'baseUrl', 'apiKey'].includes(key))
      || !validProviderApiKey(value.apiKey)) return Promise.resolve({ ok: false, code: 'invalid_config' });
    const document = JSON.stringify({ version: 1, ...binding, apiKey: value.apiKey });
    return this.serialized(async () => {
      let temporary: string | undefined;
      try {
        this.encryptionReady();
        await this.requireDirectory();
        if ((await readdir(this.directory)).length >= MAX_CREDENTIALS) throw failure();
        const credentialRef = randomUUID();
        const encrypted = this.storage.encryptString(document);
        if (!Buffer.isBuffer(encrypted) || !encrypted.length || encrypted.length > MAX_FILE_BYTES) throw failure();
        temporary = join(this.directory, `${credentialRef}.tmp`);
        const handle = await open(temporary, 'wx', 0o600);
        try { await handle.writeFile(encrypted); await handle.sync(); }
        finally { await handle.close(); }
        await rename(temporary, join(this.directory, `${credentialRef}.bin`));
        temporary = undefined;
        return { ok: true, credentialRef };
      } catch { return { ok: false, code: 'credential_storage' }; }
      finally { if (temporary) await unlink(temporary).catch(() => undefined); }
    });
  }

  read(reference: unknown, binding: Scope): Promise<string> {
    const expected = scope(binding);
    if (typeof reference !== 'string' || !REFERENCE.test(reference) || !expected) return Promise.reject(failure());
    return this.serialized(async () => {
      try {
        this.encryptionReady();
        await this.requireDirectory();
        const path = join(this.directory, `${reference}.bin`);
        const info = await lstat(path);
        if (!info.isFile() || info.isSymbolicLink() || info.nlink !== 1 || info.size > MAX_FILE_BYTES
          || (process.platform !== 'win32' && (info.mode & 0o077))) throw failure();
        const handle = await open(path, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0));
        try {
          const opened = await handle.stat();
          if (!opened.isFile() || opened.nlink !== 1 || opened.dev !== info.dev || opened.ino !== info.ino || opened.size > MAX_FILE_BYTES) throw failure();
          const bytes = Buffer.alloc(MAX_FILE_BYTES + 1);
          let length = 0;
          while (length < bytes.length) {
            const result = await handle.read(bytes, length, bytes.length - length, null);
            if (!result.bytesRead) break;
            length += result.bytesRead;
          }
          if (length === 0 || length > MAX_FILE_BYTES) throw failure();
          const document: unknown = JSON.parse(this.storage.decryptString(bytes.subarray(0, length)));
          if (!document || typeof document !== 'object' || Array.isArray(document)) throw failure();
          const value = document as Record<string, unknown>;
          if (Object.keys(value).length !== 4 || value.version !== 1 || value.protocol !== expected.protocol
            || value.baseUrl !== expected.baseUrl || !validProviderApiKey(value.apiKey)) throw failure();
          return value.apiKey;
        } finally { await handle.close(); }
      } catch { throw failure(); }
    });
  }

  remove(reference: unknown): Promise<void> {
    if (typeof reference !== 'string' || !REFERENCE.test(reference)) return Promise.reject(failure());
    return this.serialized(async () => {
      try {
        await this.requireDirectory();
        await unlink(join(this.directory, `${reference}.bin`)).catch((error: NodeJS.ErrnoException) => {
          if (error.code !== 'ENOENT') throw error;
        });
      } catch { throw failure(); }
    });
  }
}
