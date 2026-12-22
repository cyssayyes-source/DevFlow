import type { BackendBinding } from './httpTransport.js';
import { checkContractJson } from './contractJson.js';
import { DesktopLifecycleCodec, canonicalLifecycleJson, type Listening, type LifecycleErrorDocument } from './lifecycleCodec.js';
import { lifecycleSchema } from './lifecycleContracts.generated.js';
import { OwnerHandshakeCodec, type OwnerListening } from './ownerHandshakeCodec.js';
import { ProfileCodec, LogicalProfilesCodec, CombinedProfilesCodec, CompactionProfilesCodec, ProfileError, canonicalProfileEndpoint, PROFILES_CAPABILITY,
  LOGICAL_PROFILES_CAPABILITY, COMBINED_PROFILES_CAPABILITY, COMPACTION_PROFILES_CAPABILITY, type ProfileKind, type RegisterRequest, type RevokeRequest, type GetRequest,
  type ListRequest, type HistoryRequest, type ProfilesDocuments, type LogicalProfilesDocuments, type CombinedProfilesDocuments, type CompactionProfilesDocuments } from './profilesCodec.js';

export interface ProfileClientOptions {
  readonly fetch?: (input: string, init: RequestInit) => Promise<Response>;
  readonly requestTimeoutMs?: number;
}

export class ProfileHttpError extends ProfileError {
  constructor(code: string, readonly status: number) { super(code); this.name = 'ProfileHttpError'; }
}

const MAX_REQUEST_BYTES = 16_384;
const MAX_RESPONSE_BYTES = 262_144;
const profileErrors: Readonly<Record<string, readonly string[]>> = {
  401: ['AUTHENTICATION_REQUIRED'], 404: ['NOT_FOUND'], 405: ['METHOD_NOT_ALLOWED'],
  409: ['DESKTOP_PROFILE_REQUEST_CONFLICT', 'DESKTOP_PROFILE_VERSION_CONFLICT', 'DESKTOP_PROFILE_REVOKED',
    'DESKTOP_PROFILE_NOT_MANAGED', 'DESKTOP_PROFILE_IN_USE', 'DESKTOP_PROFILE_PRESET_CHANGED', 'DESKTOP_PROFILE_INSTANCE_CHANGED',
    'DESKTOP_PROFILE_PROTOCOL_MISMATCH'],
  422: ['INVALID_REQUEST'], 429: ['DESKTOP_PROFILE_LIMIT'], 500: ['INTERNAL_ERROR'], 503: ['SERVICE_UNAVAILABLE'],
};
const desktopErrors: Readonly<Record<string, readonly string[]>> = lifecycleSchema['x-devflow-http'].error_statuses;
type Operation = 'register' | 'resolve-register' | 'revoke' | 'resolve-revoke' | 'get' | 'list' | 'history';
const prefixes = { [PROFILES_CAPABILITY]: '/desktop-profiles/v1', [LOGICAL_PROFILES_CAPABILITY]: '/desktop-profiles/v2',
  [COMBINED_PROFILES_CAPABILITY]: '/desktop-profiles/v3', [COMPACTION_PROFILES_CAPABILITY]: '/desktop-profiles/v4' } as const;
interface ProfileDocumentCodec<Documents extends ProfilesDocuments> {
  encode<K extends ProfileKind>(kind: K, input: unknown): Buffer;
  decode<K extends ProfileKind>(kind: K, bytes: Uint8Array): Documents[K];
}

function same(left: unknown, right: unknown): boolean {
  return canonicalLifecycleJson(left) === canonicalLifecycleJson(right);
}

/** Main-only non-secret registration and original mutation receipt queries. */
class ProfileHttpClient<Documents extends ProfilesDocuments> {
  readonly #codec: ProfileDocumentCodec<Documents>;
  readonly #prefix: typeof prefixes[keyof typeof prefixes];
  readonly #desktopCodec = new DesktopLifecycleCodec();
  readonly #origin: string;
  readonly #fetch: (input: string, init: RequestInit) => Promise<Response>;
  readonly #timeoutMs: number;
  readonly #active = new Set<AbortController>();
  #token: string;
  #retired = false;
  readonly instanceId: string;

  constructor(binding: BackendBinding, listening: Listening | OwnerListening, options: ProfileClientOptions,
    codec: ProfileDocumentCodec<Documents>, protocol: keyof typeof prefixes) {
    this.#codec = codec;
    this.#prefix = prefixes[protocol];
    try {
      checkContractJson(binding);
      checkContractJson(listening);
      (listening.protocol_version === 2 ? new OwnerHandshakeCodec() : this.#desktopCodec).validate('Listening', listening);
      if (Object.keys(binding).length !== 3 || !/^[a-f0-9]{64}$/.test(binding.token)
        || binding.host !== listening.host || binding.port !== listening.port) throw new Error();
    } catch { throw new ProfileError('PROFILE_BINDING_INVALID'); }
    const { versions } = listening;
    if (!listening.compatible || versions.api !== 2 || versions.event !== 2 || versions.hitl !== 1
      || versions.question !== 1 || versions.tools !== 2 || versions.graph !== 1) {
      throw new ProfileError('PROFILE_PROTOCOL_INCOMPATIBLE');
    }
    if (!listening.capabilities.includes(protocol)) throw new ProfileError('PROFILE_CAPABILITY_UNAVAILABLE');
    this.#timeoutMs = options.requestTimeoutMs ?? 15_000;
    if (!Number.isSafeInteger(this.#timeoutMs) || this.#timeoutMs < 1 || this.#timeoutMs > 120_000) {
      throw new ProfileError('PROFILE_OPTIONS_INVALID');
    }
    this.#origin = `http://${binding.host}:${binding.port}`;
    this.#token = binding.token;
    this.#fetch = options.fetch ?? globalThis.fetch;
    this.instanceId = listening.instance_id;
  }

  register(input: RegisterRequest, signal?: AbortSignal): Promise<Documents['MutationResult']> {
    return this.registration('register', input, signal);
  }

  resolveRegister(input: RegisterRequest, signal?: AbortSignal): Promise<Documents['MutationResult']> {
    return this.registration('resolve-register', input, signal);
  }

  revoke(input: RevokeRequest, signal?: AbortSignal): Promise<Documents['MutationResult']> {
    return this.revocation('revoke', input, signal);
  }

  resolveRevoke(input: RevokeRequest, signal?: AbortSignal): Promise<Documents['MutationResult']> {
    return this.revocation('resolve-revoke', input, signal);
  }

  get(input: GetRequest, signal?: AbortSignal): Promise<Documents['RecordResult']> {
    try {
      const body = this.encode('GetRequest', input);
      const expected = this.#codec.decode('GetRequest', body);
      return this.request('get', 'RecordResult', body, signal).then((value) => {
        const result = this.instance(value);
        const record = result.record;
        if (record && (record.proposal.config_id !== expected.config_id
          || (expected.version !== null && record.profile_version !== expected.version)
          || (expected.version === null && record.status === 'historical'))) this.mismatch();
        return result;
      });
    } catch (error) { return Promise.reject(error); }
  }

  list(input: ListRequest, signal?: AbortSignal): Promise<Documents['ProfilePage']> {
    try {
      const body = this.encode('ListRequest', input);
      const expected = this.#codec.decode('ListRequest', body);
      return this.request('list', 'ProfilePage', body, signal).then((value) => {
        const result = this.instance(value);
        if (result.items.length > expected.limit || result.items.some((item) => item.proposal.config_id <= expected.after)) this.mismatch();
        return result;
      });
    } catch (error) { return Promise.reject(error); }
  }

  history(input: HistoryRequest, signal?: AbortSignal): Promise<Documents['ProfileHistory']> {
    try {
      const body = this.encode('HistoryRequest', input);
      const expected = this.#codec.decode('HistoryRequest', body);
      return this.request('history', 'ProfileHistory', body, signal).then((value) => {
        const result = this.instance(value);
        if (result.config_id !== expected.config_id || result.items.length > expected.limit
          || result.items.some((item) => item.profile_version <= expected.after_version)) this.mismatch();
        return result;
      });
    } catch (error) { return Promise.reject(error); }
  }

  /** Dispose the transport only; this neither revokes a profile nor cancels its Runs. */
  close(): void { this.retire(); }

  retire(): void {
    this.#retired = true;
    this.#token = '';
    for (const controller of this.#active) controller.abort();
  }

  private registration(operation: 'register' | 'resolve-register', input: RegisterRequest,
    signal?: AbortSignal): Promise<Documents['MutationResult']> {
    try {
      const body = this.encode('RegisterRequest', input);
      const expected = this.#codec.decode('RegisterRequest', body);
      const proposal = { ...expected.proposal, endpoint: canonicalProfileEndpoint(expected.proposal.endpoint) };
      return this.request(operation, 'MutationResult', body, signal).then((value) => {
        const result = this.instance(value);
        if (result.receipt === null) {
          if (operation === 'register') this.mismatch();
        } else if (result.receipt.action !== 'register' || result.receipt.idempotency_key !== expected.idempotency_key
          || result.receipt.config_id !== proposal.config_id || result.receipt.config_version !== (proposal.expected_version ?? 0) + 1
          || !same(result.record!.proposal, proposal) || result.receipt.completed_at !== result.record!.created_at) this.mismatch();
        return result;
      });
    } catch (error) { return Promise.reject(error); }
  }

  private revocation(operation: 'revoke' | 'resolve-revoke', input: RevokeRequest,
    signal?: AbortSignal): Promise<Documents['MutationResult']> {
    try {
      const body = this.encode('RevokeRequest', input);
      const expected = this.#codec.decode('RevokeRequest', body);
      return this.request(operation, 'MutationResult', body, signal).then((value) => {
        const result = this.instance(value);
        if (result.receipt === null) {
          if (operation === 'revoke') this.mismatch();
        } else if (result.receipt.action !== 'revoke' || result.receipt.idempotency_key !== expected.idempotency_key
          || result.receipt.config_id !== expected.config_id || result.receipt.config_version !== expected.expected_version) this.mismatch();
        return result;
      });
    } catch (error) { return Promise.reject(error); }
  }

  private encode(kind: ProfileKind, input: { readonly instance_id: string }): Buffer {
    this.checkOpen();
    const body = this.#codec.encode(kind, input);
    if (body.byteLength > MAX_REQUEST_BYTES) throw new ProfileError('PROFILE_LIMIT_EXCEEDED');
    if (input.instance_id !== this.instanceId) throw new ProfileError('PROFILE_INSTANCE_CHANGED');
    return body;
  }

  private instance<T extends { readonly instance_id: string }>(value: T): T {
    if (value.instance_id !== this.instanceId) this.mismatch();
    return value;
  }

  private mismatch(): never { throw new ProfileError('PROFILE_EVIDENCE_MISMATCH'); }

  private checkOpen(): void {
    if (this.#retired) throw new ProfileError('PROFILE_CLOSED');
  }

  private error(status: number, body: Uint8Array): ProfileHttpError {
    let code: string;
    try {
      const value = this.#codec.decode('Error', body);
      if (!profileErrors[String(status)]?.includes(value.error_code)) throw new Error();
      code = value.error_code;
    } catch {
      try {
        const value = this.#desktopCodec.decode('Error', body) as LifecycleErrorDocument;
        if (!desktopErrors[String(status)]?.includes(value.error_code)) throw new Error();
        code = value.error_code;
      } catch { throw new ProfileError('PROFILE_INVALID_RESPONSE'); }
    }
    return new ProfileHttpError(code, status);
  }

  private async request<K extends ProfileKind>(operation: Operation, kind: K, body: Buffer | undefined,
    external?: AbortSignal): Promise<Documents[K]> {
    this.checkOpen();
    if (external?.aborted) throw new ProfileError('PROFILE_CANCELLED');
    if (this.#active.size >= 4) throw new ProfileError('PROFILE_BUSY');
    const controller = new AbortController();
    this.#active.add(controller);
    let timedOut = false;
    const abort = () => controller.abort();
    external?.addEventListener('abort', abort, { once: true });
    const timer = setTimeout(() => { timedOut = true; controller.abort(); }, this.#timeoutMs);
    let response: Response | undefined;
    let reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
    const cancelReader = () => { void reader?.cancel().catch(() => undefined); };
    controller.signal.addEventListener('abort', cancelReader, { once: true });
    const check = () => {
      this.checkOpen();
      if (controller.signal.aborted) throw new ProfileError(timedOut ? 'PROFILE_TIMEOUT' : 'PROFILE_CANCELLED');
    };
    try {
      const url = `${this.#origin}${this.#prefix}/${operation}`;
      const headers = { Accept: 'application/json', Authorization: `Bearer ${this.#token}`, 'Content-Type': 'application/json' };
      check();
      const pending = this.#fetch(url, { method: 'POST', headers, body: body ? Buffer.from(body) : undefined,
        signal: controller.signal, redirect: 'manual', credentials: 'omit', cache: 'no-store' });
      body = undefined;
      response = await new Promise<Response>((resolve, reject) => {
        let finished = false;
        const cancelled = () => { finished = true; reject(new ProfileError('PROFILE_CANCELLED')); };
        controller.signal.addEventListener('abort', cancelled, { once: true });
        void pending.then((value) => {
          controller.signal.removeEventListener('abort', cancelled);
          if (finished) { void value.body?.cancel().catch(() => undefined); return; }
          finished = true;
          resolve(value);
        }, () => {
          controller.signal.removeEventListener('abort', cancelled);
          if (!finished) { finished = true; reject(new ProfileError('PROFILE_NETWORK_ERROR')); }
        });
        if (controller.signal.aborted) cancelled();
      });
      check();
      if (response.redirected || (response.status >= 300 && response.status < 400)
        || (response.url && response.url !== url)) throw new ProfileError('PROFILE_REDIRECT_REJECTED');
      if (response.status !== 200 && !Object.hasOwn(profileErrors, response.status)
        && !Object.hasOwn(desktopErrors, response.status)) throw new ProfileError('PROFILE_INVALID_RESPONSE');
      if (response.headers.get('content-type')?.split(';', 1)[0]?.trim().toLowerCase() !== 'application/json'
        || !response.headers.get('cache-control')?.split(',').some((value) => value.trim().toLowerCase() === 'no-store')
        || !response.body) throw new ProfileError('PROFILE_INVALID_RESPONSE');
      const length = response.headers.get('content-length');
      if (length !== null && (!/^\d+$/.test(length) || Number(length) > MAX_RESPONSE_BYTES)) {
        throw new ProfileError('PROFILE_LIMIT_EXCEEDED');
      }
      reader = response.body.getReader();
      const document = Buffer.allocUnsafe(MAX_RESPONSE_BYTES);
      let bytes = 0;
      while (true) {
        check();
        const chunk = await reader.read();
        check();
        if (chunk.done) break;
        if (bytes + chunk.value.byteLength > MAX_RESPONSE_BYTES) throw new ProfileError('PROFILE_LIMIT_EXCEEDED');
        document.set(chunk.value, bytes);
        bytes += chunk.value.byteLength;
      }
      if (length !== null && Number(length) !== bytes) throw new ProfileError('PROFILE_INVALID_RESPONSE');
      if (response.status !== 200) throw this.error(response.status, document.subarray(0, bytes));
      try { return this.#codec.decode(kind, document.subarray(0, bytes)); }
      catch { throw new ProfileError('PROFILE_INVALID_RESPONSE'); }
    } catch (error) {
      check();
      if (error instanceof ProfileError) throw error;
      throw new ProfileError('PROFILE_NETWORK_ERROR');
    } finally {
      body = undefined;
      clearTimeout(timer);
      external?.removeEventListener('abort', abort);
      controller.signal.removeEventListener('abort', cancelReader);
      if (reader) {
        void reader.cancel().catch(() => undefined);
        reader.releaseLock();
      } else { void response?.body?.cancel().catch(() => undefined); }
      this.#active.delete(controller);
    }
  }
}

export class DesktopProfileClient extends ProfileHttpClient<ProfilesDocuments> {
  constructor(binding: BackendBinding, listening: Listening | OwnerListening, options: ProfileClientOptions = {}) {
    super(binding, listening, options, new ProfileCodec(), PROFILES_CAPABILITY);
  }
}
export class LogicalDesktopProfileClient extends ProfileHttpClient<LogicalProfilesDocuments> {
  constructor(binding: BackendBinding, listening: Listening | OwnerListening, options: ProfileClientOptions = {}) {
    super(binding, listening, options, new LogicalProfilesCodec(), LOGICAL_PROFILES_CAPABILITY);
  }
}
export class CombinedDesktopProfileClient extends ProfileHttpClient<CombinedProfilesDocuments> {
  constructor(binding: BackendBinding, listening: Listening | OwnerListening, options: ProfileClientOptions = {}) {
    super(binding, listening, options, new CombinedProfilesCodec(), COMBINED_PROFILES_CAPABILITY);
  }
}

export class CompactionDesktopProfileClient extends ProfileHttpClient<CompactionProfilesDocuments> {
  constructor(binding: BackendBinding, listening: Listening | OwnerListening, options: ProfileClientOptions = {}) {
    super(binding, listening, options, new CompactionProfilesCodec(), COMPACTION_PROFILES_CAPABILITY);
  }
}

export { DesktopProfileClient as DesktopProfilesClient, ProfileHttpError as DesktopProfilesHttpError };
