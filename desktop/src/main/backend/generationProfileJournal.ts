import { randomUUID } from 'node:crypto';
import { constants } from 'node:fs';
import { lstat, mkdir, open, rename, unlink } from 'node:fs/promises';
import { isAbsolute, join } from 'node:path';
import type { GenerationCredentialSource } from '../../shared/generationCredentials.js';
import type { ProviderSecretStorage } from '../providerCredentials.js';
import { checkContractJson, decodeContractJson } from './contractJson.js';
import { generationCredentialSource, requireGenerationCredentialTarget } from './generationCredentials.js';
import { GenerationError } from './generationCodec.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';
import { ProfilesCodec, canonicalProfileEndpoint, type RegisterRequest, type RevokeRequest, type MutationResult } from './profilesCodec.js';

export type ProfileMutation = { readonly operation: 'register'; readonly request: RegisterRequest; readonly credential: GenerationCredentialSource }
  | { readonly operation: 'revoke'; readonly request: RevokeRequest };
export type ProfileMutationOutcome = { readonly handle: string; readonly outcome: 'observed'; readonly result: MutationResult }
  | { readonly handle: string; readonly outcome: 'unknown' | 'rejected'; readonly code: string };
export interface ProfileJournalEntry {
  readonly handle: string;
  readonly mutation: ProfileMutation;
  readonly result: ProfileMutationOutcome | null;
}
export interface GenerationProfileJournalPort {
  load(): Promise<readonly ProfileJournalEntry[]>;
  save(entries: readonly ProfileJournalEntry[]): Promise<void>;
}

const MAX_BYTES = 8 * 1024 * 1024;
const UUID = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;
const same = (a: unknown, b: unknown) => canonicalLifecycleJson(a) === canonicalLifecycleJson(b);
function failure(): never { throw new GenerationError('GENERATION_PROFILE_STORAGE_FAILED'); }
function fields(value: unknown, names: readonly string[]): asserts value is Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== names.length
    || Object.keys(value).some((key) => !names.includes(key))) failure();
}

/** Stored facts are not current selection authority; re-selection still requires the original backend. */
export function validateProfileJournal(input: unknown): readonly ProfileJournalEntry[] {
  try {
    checkContractJson(input, { maxBytes: MAX_BYTES, maxDepth: 64, maxNodes: 500_000 });
    if (!Array.isArray(input) || input.length > 256) return failure();
    const codec = new ProfilesCodec(), handles = new Set<string>(), keys = new Set<string>(), pending = new Set<string>();
    for (const value of input) {
      fields(value, ['handle', 'mutation', 'result']);
      if (typeof value.handle !== 'string' || !UUID.test(value.handle) || handles.has(value.handle)) failure();
      handles.add(value.handle);
      const mutation = value.mutation;
      if (!mutation || typeof mutation !== 'object') failure();
      const registration = (mutation as ProfileMutation).operation === 'register';
      fields(mutation, registration ? ['operation', 'request', 'credential'] : ['operation', 'request']);
      if (!registration && mutation.operation !== 'revoke') failure();
      codec.validate(registration ? 'RegisterRequest' : 'RevokeRequest', mutation.request);
      const original = mutation as unknown as ProfileMutation;
      const configId = original.operation === 'register' ? original.request.proposal.config_id : original.request.config_id;
      const key = `${original.operation}:${original.request.idempotency_key}`;
      if (keys.has(key) || pending.has(configId)) failure();
      keys.add(key);
      if (original.operation === 'register') {
        const source = generationCredentialSource(original.credential);
        if (!same(source, original.credential)) failure();
        requireGenerationCredentialTarget(source, { endpoint: original.request.proposal.endpoint, purpose: 'generation',
          trusted_local_development: false, api_profile: original.request.proposal.provider_id === 'openai'
            ? 'openai.responses.v1' : 'deepseek.chat-completions.v1' });
      }
      const outcome = value.result;
      if (outcome !== null) {
        fields(outcome, (outcome as ProfileMutationOutcome)?.outcome === 'observed' ? ['handle', 'outcome', 'result'] : ['handle', 'outcome', 'code']);
        if (outcome.handle !== value.handle) failure();
        if (outcome.outcome === 'observed') {
          codec.validate('MutationResult', outcome.result);
          const result = outcome.result as MutationResult, receipt = result.receipt;
          if (!receipt || receipt.action !== original.operation || receipt.idempotency_key !== original.request.idempotency_key
            || receipt.config_id !== configId) failure();
          if (original.operation === 'register') {
            if (!same(result.record!.proposal, { ...original.request.proposal, endpoint: canonicalProfileEndpoint(original.request.proposal.endpoint) })
              || receipt.config_version !== (original.request.proposal.expected_version ?? 0) + 1
              || receipt.completed_at !== result.record!.created_at) failure();
          } else if (receipt.config_version !== original.request.expected_version) failure();
        } else if (!['unknown', 'rejected'].includes(outcome.outcome as string)
          || typeof outcome.code !== 'string' || !/^[A-Z][A-Z0-9_]{0,127}$/.test(outcome.code)) failure();
      }
      if (outcome === null || outcome.outcome === 'unknown') pending.add(configId);
    }
    return freezeLifecycle(structuredClone(input)) as readonly ProfileJournalEntry[];
  } catch { return failure(); }
}

/** A bounded main-only encrypted journal. No credentials, tokens or Run request text are accepted. */
export class GenerationProfileJournal implements GenerationProfileJournalPort {
  #pending: Promise<unknown> = Promise.resolve();
  constructor(private readonly directory: string, private readonly storage: ProviderSecretStorage) {
    if (!isAbsolute(directory)) failure();
  }
  private serial<T>(operation: () => Promise<T>): Promise<T> {
    const result = this.#pending.then(operation, operation);
    this.#pending = result.then(() => undefined, () => undefined);
    return result;
  }
  private async ready(): Promise<void> {
    if (!this.storage.isEncryptionAvailable() || this.storage.getSelectedStorageBackend?.() === 'basic_text') failure();
    await mkdir(this.directory, { recursive: true, mode: 0o700 });
    const info = await lstat(this.directory);
    if (!info.isDirectory() || info.isSymbolicLink() || (process.platform !== 'win32' && (info.mode & 0o077))) failure();
  }
  load(): Promise<readonly ProfileJournalEntry[]> {
    return this.serial(async () => {
      try {
        await this.ready();
        const path = join(this.directory, 'profiles.bin');
        const info = await lstat(path).catch((error: NodeJS.ErrnoException) => {
          if (error.code === 'ENOENT') return null;
          throw error;
        });
        if (!info) return [];
        if (!info.isFile() || info.isSymbolicLink() || info.nlink !== 1 || info.size > MAX_BYTES + 65_536
          || (process.platform !== 'win32' && (info.mode & 0o077))) failure();
        const handle = await open(path, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0));
        try {
          const opened = await handle.stat();
          if (!opened.isFile() || opened.nlink !== 1 || opened.dev !== info.dev || opened.ino !== info.ino
            || opened.size > MAX_BYTES + 65_536) failure();
          const bytes = Buffer.alloc(MAX_BYTES + 65_537);
          let length = 0;
          while (length < bytes.length) {
            const chunk = await handle.read(bytes, length, bytes.length - length, null);
            if (!chunk.bytesRead) break;
            length += chunk.bytesRead;
          }
          if (!length || length === bytes.length) failure();
          const document = decodeContractJson(this.storage.decryptString(bytes.subarray(0, length)), {
            integerNumbersOnly: true, limits: { maxBytes: MAX_BYTES, maxDepth: 64, maxNodes: 500_000 } });
          fields(document, ['version', 'entries']);
          if (document.version !== 1) failure();
          return validateProfileJournal(document.entries);
        } finally { await handle.close(); }
      } catch { return failure(); }
    });
  }
  save(input: readonly ProfileJournalEntry[]): Promise<void> {
    const entries = validateProfileJournal(input);
    const document = canonicalLifecycleJson({ version: 1, entries });
    if (Buffer.byteLength(document) > MAX_BYTES) failure();
    return this.serial(async () => {
      let temporary: string | undefined;
      try {
        await this.ready();
        const encrypted = this.storage.encryptString(document);
        if (!Buffer.isBuffer(encrypted) || !encrypted.length || encrypted.length > MAX_BYTES + 65_536) failure();
        temporary = join(this.directory, `${randomUUID()}.tmp`);
        const handle = await open(temporary, 'wx', 0o600);
        try { await handle.writeFile(encrypted); await handle.sync(); }
        finally { await handle.close(); }
        await rename(temporary, join(this.directory, 'profiles.bin'));
        temporary = undefined;
      } catch { failure(); }
      finally { if (temporary) await unlink(temporary).catch(() => undefined); }
    });
  }
}
