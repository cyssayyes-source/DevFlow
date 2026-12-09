import { isAbsolute } from 'node:path';
import type { BackendBinding } from './httpTransport.js';
import { checkContractJson } from './contractJson.js';
import { DesktopLifecycleCodec, type Listening } from './lifecycleCodec.js';
import { OwnerHandshakeCodec, type OwnerListening } from './ownerHandshakeCodec.js';
import { LOCAL_INDEX_CAPABILITY, LOCAL_INDEX_MAX_RESPONSE_BYTES, LocalIndexCodec, LocalIndexError,
  type LocalIndexStatusResult } from './localIndexCodec.js';
export { LocalIndexError, type LocalIndexStatusResult } from './localIndexCodec.js';

export interface LocalIndexManagementClient {
  status(signal?: AbortSignal): Promise<LocalIndexStatusResult>;
  setEnabled(enabled: boolean, expectedRevision: number, signal?: AbortSignal): Promise<LocalIndexStatusResult>;
  selectModel(path: string, expectedRevision: number, signal?: AbortSignal): Promise<LocalIndexStatusResult>;
}
const errors: Readonly<Record<string, readonly string[]>> = {
  401: ['AUTHENTICATION_REQUIRED'], 404: ['NOT_FOUND'], 405: ['METHOD_NOT_ALLOWED'],
  409: ['INDEX_MANAGEMENT_BUSY', 'INDEX_SETTINGS_REVISION_CONFLICT', 'INDEX_INSTANCE_CHANGED'],
  422: ['INVALID_REQUEST', 'INDEX_MODEL_NOT_READY', 'INDEX_MODEL_MISMATCH', 'INDEX_PROFILE_MISMATCH', 'INDEX_SETTINGS_INVALID',
    'INDEX_DOWNLOAD_CONFIRMATION_REQUIRED', 'INDEX_DOWNLOAD_ORIGIN_DENIED', 'INDEX_DOWNLOAD_RESPONSE_INVALID',
    'INDEX_DOWNLOAD_SIZE_MISMATCH', 'INDEX_DOWNLOAD_DIGEST_MISMATCH', 'TOOL_TIMEOUT', 'TOOL_CANCELLED'],
  500: ['INTERNAL_ERROR'], 503: ['SERVICE_UNAVAILABLE', 'INDEX_DOWNLOAD_FAILED'],
};

/** Main-only model management using the original verified backend binding; never executes a Run. */
export class LocalIndexClient implements LocalIndexManagementClient {
  readonly #codec = new LocalIndexCodec();
  readonly #origin: string;
  readonly #fetch: (input: string, init: RequestInit) => Promise<Response>;
  readonly #timeout: number;
  readonly #active = new Set<AbortController>();
  #token: string;
  #retired = false;
  #revision = -1;
  readonly instanceId: string;
  constructor(binding: BackendBinding, listening: Listening | OwnerListening,
    options: { readonly fetch?: (input: string, init: RequestInit) => Promise<Response>; readonly requestTimeoutMs?: number } = {}) {
    try {
      checkContractJson(binding); checkContractJson(listening);
      (listening.protocol_version === 2 ? new OwnerHandshakeCodec() : new DesktopLifecycleCodec()).validate('Listening', listening);
      if (Object.keys(binding).length !== 3 || !/^[a-f0-9]{64}$/.test(binding.token)
        || binding.host !== listening.host || binding.port !== listening.port) throw new Error();
    } catch { throw new LocalIndexError('INDEX_BINDING_INVALID'); }
    if (!listening.compatible || !listening.capabilities.includes(LOCAL_INDEX_CAPABILITY)) throw new LocalIndexError('INDEX_CAPABILITY_UNAVAILABLE');
    this.#timeout = options.requestTimeoutMs ?? 15_000;
    if (!Number.isSafeInteger(this.#timeout) || this.#timeout < 1 || this.#timeout > 120_000) throw new LocalIndexError('INDEX_OPTIONS_INVALID');
    this.#origin = `http://${binding.host}:${binding.port}`;
    this.#token = binding.token; this.instanceId = listening.instance_id;
    this.#fetch = options.fetch ?? globalThis.fetch;
  }
  status(signal?: AbortSignal): Promise<LocalIndexStatusResult> {
    return this.request('status', this.#codec.encode('StatusRequest', { instance_id: this.instanceId }), signal);
  }
  async setEnabled(enabled: boolean, expectedRevision: number, signal?: AbortSignal): Promise<LocalIndexStatusResult> {
    const result = await this.request('set-enabled', this.#codec.encode('SetEnabledRequest', {
      instance_id: this.instanceId, enabled, expected_settings_revision: expectedRevision }), signal);
    if (result.status.enabled !== enabled || result.status.settings_revision !== expectedRevision + 1) throw new LocalIndexError('INDEX_EVIDENCE_MISMATCH');
    return result;
  }
  async selectModel(path: string, expectedRevision: number, signal?: AbortSignal): Promise<LocalIndexStatusResult> {
    if (!isAbsolute(path) || path.includes('\0')) throw new LocalIndexError('INDEX_INVALID_DOCUMENT');
    const result = await this.request('select-model', this.#codec.encode('SelectModelRequest', {
      instance_id: this.instanceId, native_selected_path: path, expected_settings_revision: expectedRevision }), signal);
    if (!result.status.model_selected || result.status.settings_revision !== expectedRevision + 1) throw new LocalIndexError('INDEX_EVIDENCE_MISMATCH');
    return result;
  }
  retire(): void {
    this.#retired = true; this.#token = '';
    for (const controller of this.#active) controller.abort();
  }
  private open(): void { if (this.#retired) throw new LocalIndexError('INDEX_CLOSED'); }
  private async request(operation: 'status' | 'set-enabled' | 'select-model', body: Buffer, external?: AbortSignal): Promise<LocalIndexStatusResult> {
    this.open();
    if (external?.aborted) throw new LocalIndexError('INDEX_CANCELLED');
    if (this.#active.size >= 4) throw new LocalIndexError('INDEX_BUSY');
    const controller = new AbortController(); this.#active.add(controller);
    let timedOut = false;
    const abort = () => controller.abort();
    external?.addEventListener('abort', abort, { once: true });
    const timer = setTimeout(() => { timedOut = true; controller.abort(); }, this.#timeout);
    let response: Response | undefined, reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
    const cancel = () => { void reader?.cancel().catch(() => undefined); };
    controller.signal.addEventListener('abort', cancel, { once: true });
    const check = () => {
      this.open();
      if (controller.signal.aborted) throw new LocalIndexError(timedOut ? 'INDEX_TIMEOUT' : 'INDEX_CANCELLED');
    };
    try {
      const url = `${this.#origin}/local-index/v1/${operation}`;
      check();
      const pending = this.#fetch(url, { method: 'POST', headers: { Accept: 'application/json',
        Authorization: `Bearer ${this.#token}`, 'Content-Type': 'application/json' }, body: Buffer.from(body),
        signal: controller.signal, redirect: 'manual', credentials: 'omit', cache: 'no-store' });
      response = await new Promise<Response>((resolve, reject) => {
        let finished = false;
        const cancelled = () => { if (!finished) { finished = true; reject(new LocalIndexError('INDEX_CANCELLED')); } };
        controller.signal.addEventListener('abort', cancelled, { once: true });
        void pending.then((value) => {
          controller.signal.removeEventListener('abort', cancelled);
          if (finished) { void value.body?.cancel().catch(() => undefined); return; }
          finished = true; resolve(value);
        }, () => {
          controller.signal.removeEventListener('abort', cancelled);
          if (!finished) { finished = true; reject(new LocalIndexError('INDEX_NETWORK_ERROR')); }
        });
        if (controller.signal.aborted) cancelled();
      });
      check();
      if (response.redirected || response.status >= 300 && response.status < 400 || response.url && response.url !== url) throw new LocalIndexError('INDEX_REDIRECT_REJECTED');
      if (response.status !== 200 && !Object.hasOwn(errors, response.status)) throw new LocalIndexError('INDEX_INVALID_RESPONSE');
      if (response.headers.get('content-type')?.split(';', 1)[0]?.trim().toLowerCase() !== 'application/json'
        || !response.headers.get('cache-control')?.split(',').some((value) => value.trim().toLowerCase() === 'no-store')
        || !response.body) throw new LocalIndexError('INDEX_INVALID_RESPONSE');
      const length = response.headers.get('content-length');
      if (length !== null && (!/^\d+$/.test(length) || Number(length) > LOCAL_INDEX_MAX_RESPONSE_BYTES)) throw new LocalIndexError('INDEX_LIMIT_EXCEEDED');
      reader = response.body.getReader();
      const document = Buffer.allocUnsafe(LOCAL_INDEX_MAX_RESPONSE_BYTES); let bytes = 0;
      while (true) {
        check(); const item = await reader.read(); check();
        if (item.done) break;
        if (bytes + item.value.byteLength > document.byteLength) throw new LocalIndexError('INDEX_LIMIT_EXCEEDED');
        document.set(item.value, bytes); bytes += item.value.byteLength;
      }
      if (length !== null && Number(length) !== bytes) throw new LocalIndexError('INDEX_INVALID_RESPONSE');
      const raw = document.subarray(0, bytes);
      if (response.status !== 200) {
        const value = this.#codec.decode('Error', raw);
        if (!errors[String(response.status)]?.includes(value.error_code)) throw new LocalIndexError('INDEX_INVALID_RESPONSE');
        throw new LocalIndexError(value.error_code);
      }
      const result = this.#codec.decode('StatusResult', raw);
      if (result.instance_id !== this.instanceId || result.status.settings_revision < this.#revision) throw new LocalIndexError('INDEX_EVIDENCE_MISMATCH');
      this.#revision = result.status.settings_revision;
      return result;
    } catch (error) {
      check();
      if (error instanceof LocalIndexError) throw error;
      throw new LocalIndexError('INDEX_NETWORK_ERROR');
    } finally {
      clearTimeout(timer); external?.removeEventListener('abort', abort); controller.signal.removeEventListener('abort', cancel);
      if (reader) { await reader.cancel().catch(() => undefined); reader.releaseLock(); }
      else await response?.body?.cancel().catch(() => undefined);
      this.#active.delete(controller);
    }
  }
}
