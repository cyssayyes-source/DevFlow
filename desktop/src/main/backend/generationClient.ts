import type { BackendBinding } from './httpTransport.js';
import { checkContractJson } from './contractJson.js';
import { DesktopLifecycleCodec, canonicalLifecycleJson, type Listening, type LifecycleErrorDocument } from './lifecycleCodec.js';
import { lifecycleSchema } from './lifecycleContracts.generated.js';
import { OwnerHandshakeCodec, type OwnerListening } from './ownerHandshakeCodec.js';
import { GenerationCodec, LogicalGenerationCodec, GenerationError, GENERATION_CAPABILITY, LOGICAL_GENERATION_CAPABILITY,
  AUTOMATIC_HISTORY_CAPABILITY, type LogicalPrepareRequest, type LogicalPreparedGeneration, type GenerationKind, type IntentReference,
  type PrepareRequest, type ConfirmRequest, type ResolveRequest, type RevokeRequest,
  type PreparedGeneration, type GenerationStatus } from './generationCodec.js';

export interface GenerationClientOptions {
  readonly fetch?: (input: string, init: RequestInit) => Promise<Response>;
  readonly requestTimeoutMs?: number;
}

export class GenerationHttpError extends GenerationError {
  constructor(code: string, readonly status: number) { super(code); this.name = 'GenerationHttpError'; }
}

const MAX_REQUEST_BYTES = 16_384;
const MAX_RESPONSE_BYTES = 262_144;
const MAX_CONFIRM_ATTEMPTS = 1024;
const generationErrors: Readonly<Record<string, readonly string[]>> = {
  401: ['AUTHENTICATION_REQUIRED'], 404: ['NOT_FOUND'], 405: ['METHOD_NOT_ALLOWED'],
  409: ['GENERATION_CONFLICT', 'GENERATION_INSTANCE_CHANGED', 'GENERATION_ALREADY_RECEIVED',
    'GENERATION_OPERATION_PENDING', 'RUN_CREATION_INTENT_MISMATCH', 'RUN_CREATION_INTENT_NOT_FOUND',
    'RUN_CREATION_OWNER_CHANGED', 'RUN_CREATION_INTENT_REVOKED', 'RUN_CREATION_INTENT_EXPIRED',
    'RUN_CREATION_ALREADY_CONSUMED', 'RUN_CREATION_CONFIRMATION_REUSED', 'RUN_VERSION_CONFLICT',
    'RUN_VERSION_REQUIRED', 'RUN_AUTHORIZATION_REVOKED', 'GENERATION_PROTOCOL_MISMATCH'],
  422: ['INVALID_REQUEST'], 429: ['GENERATION_CAPACITY'], 500: ['INTERNAL_ERROR'], 503: ['SERVICE_UNAVAILABLE'],
};
const desktopErrors: Readonly<Record<string, readonly string[]>> = lifecycleSchema['x-devflow-http'].error_statuses;

function same(left: unknown, right: unknown): boolean {
  return canonicalLifecycleJson(left) === canonicalLifecycleJson(right);
}

/** Dedicated main-only channel. Creation requires an authenticated original lifecycle binding. */
class GenerationHttpClient<Request extends PrepareRequest | LogicalPrepareRequest,
  Prepared extends PreparedGeneration | LogicalPreparedGeneration> {
  readonly #codec: GenerationCodec | LogicalGenerationCodec;
  readonly #prefix: string;
  readonly #automaticHistory: boolean;
  readonly #desktopCodec = new DesktopLifecycleCodec();
  readonly #origin: string;
  readonly #fetch: (input: string, init: RequestInit) => Promise<Response>;
  readonly #timeoutMs: number;
  readonly #active = new Set<AbortController>();
  readonly #attempted = new Set<string>();
  #token: string;
  #retired = false;
  readonly instanceId: string;

  constructor(binding: BackendBinding, listening: Listening | OwnerListening,
    protocol: typeof GENERATION_CAPABILITY | typeof LOGICAL_GENERATION_CAPABILITY, options: GenerationClientOptions) {
    this.#codec = protocol === LOGICAL_GENERATION_CAPABILITY ? new LogicalGenerationCodec() : new GenerationCodec();
    this.#prefix = protocol === LOGICAL_GENERATION_CAPABILITY ? '/desktop-generation/v2' : '/desktop-generation/v1';
    try {
      checkContractJson(binding);
      checkContractJson(listening);
      (listening.protocol_version === 2 ? new OwnerHandshakeCodec() : this.#desktopCodec).validate('Listening', listening);
      if (Object.keys(binding).length !== 3 || !/^[a-f0-9]{64}$/.test(binding.token)
        || binding.host !== listening.host || binding.port !== listening.port) throw new Error();
    } catch { throw new GenerationError('GENERATION_BINDING_INVALID'); }
    const { versions } = listening;
    if (!listening.compatible || versions.api !== 2 || versions.event !== 2 || versions.hitl !== 1
      || versions.question !== 1 || versions.tools !== 2 || versions.graph !== 1) {
      throw new GenerationError('GENERATION_PROTOCOL_INCOMPATIBLE');
    }
    if (!listening.capabilities.includes(protocol)) throw new GenerationError('GENERATION_CAPABILITY_UNAVAILABLE');
    this.#automaticHistory = protocol === LOGICAL_GENERATION_CAPABILITY && listening.capabilities.includes(AUTOMATIC_HISTORY_CAPABILITY);
    this.#timeoutMs = options.requestTimeoutMs ?? 15_000;
    if (!Number.isSafeInteger(this.#timeoutMs) || this.#timeoutMs < 1 || this.#timeoutMs > 120_000) {
      throw new GenerationError('GENERATION_OPTIONS_INVALID');
    }
    this.#origin = `http://${binding.host}:${binding.port}`;
    this.#token = binding.token;
    this.#fetch = options.fetch ?? globalThis.fetch;
    this.instanceId = listening.instance_id;
  }

  prepare(input: Request, signal?: AbortSignal): Promise<Prepared> {
    try {
      const body = this.encode('PrepareRequest', input);
      const expected = this.#codec.decode('PrepareRequest', body) as Request;
      const automaticHistory = 'contract_version' in expected && expected.contract_version === AUTOMATIC_HISTORY_CAPABILITY;
      if (automaticHistory && !this.#automaticHistory) throw new GenerationError('GENERATION_CAPABILITY_UNAVAILABLE');
      const path = automaticHistory ? '/desktop-generation/v3/prepare' : `${this.#prefix}/prepare`;
      return this.request(path, 'PreparedGeneration', body, signal).then((value) => {
        const result = value as Prepared;
        if (result.instance_id !== this.instanceId || result.session_id !== expected.session_id
          || result.idempotency_key !== expected.idempotency_key || result.intent.confirmation_scope !== expected.confirmation_scope
          || !same(result.request, expected.request)) throw new GenerationError('GENERATION_EVIDENCE_MISMATCH');
        return result;
      });
    } catch (error) { return Promise.reject(error); }
  }

  confirm(input: ConfirmRequest, signal?: AbortSignal): Promise<GenerationStatus> {
    try {
      const body = this.encode('ConfirmRequest', input);
      const reference = structuredClone(input.intent);
      const confirmationId = input.confirmation_id;
      const attempt = `${reference.instance_id}/${reference.intent_id}`;
      return this.request(`${this.#prefix}/confirm`, 'GenerationStatus', body, signal, () => {
        if (this.#attempted.has(attempt)) throw new GenerationError('GENERATION_CONFIRM_ALREADY_ATTEMPTED');
        if (this.#attempted.size >= MAX_CONFIRM_ATTEMPTS) throw new GenerationError('GENERATION_ATTEMPT_CAPACITY');
        // Receipt loss never permits a second credential upload, even with a different digest or confirmation ID.
        this.#attempted.add(attempt);
      }).then((value) => {
        const result = this.status(value, reference);
        if (result.confirmation_id !== confirmationId) throw new GenerationError('GENERATION_EVIDENCE_MISMATCH');
        return result;
      });
    } catch (error) { return Promise.reject(error); }
  }

  resolve(input: ResolveRequest, signal?: AbortSignal): Promise<GenerationStatus> {
    try {
      const body = this.encode('ResolveRequest', input);
      const reference = structuredClone(input.intent);
      return this.request(`${this.#prefix}/resolve`, 'GenerationStatus', body, signal).then((value) => this.status(value, reference));
    } catch (error) { return Promise.reject(error); }
  }

  revoke(input: RevokeRequest, signal?: AbortSignal): Promise<GenerationStatus> {
    try {
      const body = this.encode('RevokeRequest', input);
      const reference = structuredClone(input.intent);
      return this.request(`${this.#prefix}/revoke`, 'GenerationStatus', body, signal).then((value) => this.status(value, reference));
    } catch (error) { return Promise.reject(error); }
  }

  /** Dispose only this channel; no claim of execution cancellation or safe backend exit. */
  close(): void { this.retire(); }

  retire(): void {
    this.#retired = true;
    this.#token = '';
    for (const controller of this.#active) controller.abort();
  }

  private encode(kind: GenerationKind, input: { readonly instance_id: string }): Buffer {
    this.checkOpen();
    const body = this.#codec.encode(kind, input);
    if (body.byteLength > MAX_REQUEST_BYTES) throw new GenerationError('GENERATION_LIMIT_EXCEEDED');
    if (input.instance_id !== this.instanceId) throw new GenerationError('GENERATION_INSTANCE_CHANGED');
    return body;
  }

  private status(value: unknown, reference: IntentReference): GenerationStatus {
    const result = value as GenerationStatus;
    if (result.instance_id !== this.instanceId || !same(result.intent, reference)) {
      throw new GenerationError('GENERATION_EVIDENCE_MISMATCH');
    }
    return result;
  }

  private checkOpen(): void {
    if (this.#retired) throw new GenerationError('GENERATION_CLOSED');
  }

  private error(status: number, body: Uint8Array): GenerationHttpError {
    let code: string;
    try {
      const value = this.#codec.decode('Error', body) as { readonly error_code: string };
      if (!generationErrors[String(status)]?.includes(value.error_code)) throw new Error();
      code = value.error_code;
    } catch {
      try {
        const value = this.#desktopCodec.decode('Error', body) as LifecycleErrorDocument;
        if (!desktopErrors[String(status)]?.includes(value.error_code)) throw new Error();
        code = value.error_code;
      } catch { throw new GenerationError('GENERATION_INVALID_RESPONSE'); }
    }
    return new GenerationHttpError(code, status);
  }

  private async request(path: string, kind: GenerationKind, body: Buffer | undefined,
    external?: AbortSignal, beforeSend?: () => void): Promise<unknown> {
    this.checkOpen();
    if (external?.aborted) throw new GenerationError('GENERATION_CANCELLED');
    if (this.#active.size >= 4) throw new GenerationError('GENERATION_BUSY');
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
      if (controller.signal.aborted) throw new GenerationError(timedOut ? 'GENERATION_TIMEOUT' : 'GENERATION_CANCELLED');
    };
    try {
      const url = `${this.#origin}${path}`;
      const headers = { Accept: 'application/json', Authorization: `Bearer ${this.#token}`, 'Content-Type': 'application/json' };
      check();
      beforeSend?.();
      const pending = this.#fetch(url, { method: 'POST', headers, body: body ? Buffer.from(body) : undefined,
        signal: controller.signal, redirect: 'manual', credentials: 'omit', cache: 'no-store' });
      body = undefined;
      response = await new Promise<Response>((resolve, reject) => {
        let finished = false;
        const cancelled = () => { finished = true; reject(new GenerationError('GENERATION_CANCELLED')); };
        controller.signal.addEventListener('abort', cancelled, { once: true });
        void pending.then((value) => {
          controller.signal.removeEventListener('abort', cancelled);
          if (finished) { void value.body?.cancel().catch(() => undefined); return; }
          finished = true;
          resolve(value);
        }, () => {
          controller.signal.removeEventListener('abort', cancelled);
          if (!finished) { finished = true; reject(new GenerationError('GENERATION_NETWORK_ERROR')); }
        });
        if (controller.signal.aborted) cancelled();
      });
      check();
      if (response.redirected || (response.status >= 300 && response.status < 400)
        || (response.url && response.url !== url)) throw new GenerationError('GENERATION_REDIRECT_REJECTED');
      if (response.status !== 200 && !Object.hasOwn(generationErrors, response.status)
        && !Object.hasOwn(desktopErrors, response.status)) throw new GenerationError('GENERATION_INVALID_RESPONSE');
      if (response.headers.get('content-type')?.split(';', 1)[0]?.trim().toLowerCase() !== 'application/json'
        || !response.headers.get('cache-control')?.split(',').some((value) => value.trim().toLowerCase() === 'no-store')
        || !response.body) throw new GenerationError('GENERATION_INVALID_RESPONSE');
      const length = response.headers.get('content-length');
      if (length !== null && (!/^\d+$/.test(length) || Number(length) > MAX_RESPONSE_BYTES)) {
        throw new GenerationError('GENERATION_LIMIT_EXCEEDED');
      }
      reader = response.body.getReader();
      const document = Buffer.allocUnsafe(MAX_RESPONSE_BYTES);
      let bytes = 0;
      while (true) {
        check();
        const chunk = await reader.read();
        check();
        if (chunk.done) break;
        if (bytes + chunk.value.byteLength > MAX_RESPONSE_BYTES) throw new GenerationError('GENERATION_LIMIT_EXCEEDED');
        document.set(chunk.value, bytes);
        bytes += chunk.value.byteLength;
      }
      if (length !== null && Number(length) !== bytes) throw new GenerationError('GENERATION_INVALID_RESPONSE');
      if (response.status !== 200) throw this.error(response.status, document.subarray(0, bytes));
      try { return this.#codec.decode(kind, document.subarray(0, bytes)); }
      catch { throw new GenerationError('GENERATION_INVALID_RESPONSE'); }
    } catch (error) {
      check();
      if (error instanceof GenerationError) throw error;
      throw new GenerationError('GENERATION_NETWORK_ERROR');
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

export class DesktopGenerationClient extends GenerationHttpClient<PrepareRequest, PreparedGeneration> {
  constructor(binding: BackendBinding, listening: Listening | OwnerListening, options: GenerationClientOptions = {}) {
    super(binding, listening, GENERATION_CAPABILITY, options);
  }
}

export class LogicalDesktopGenerationClient extends GenerationHttpClient<LogicalPrepareRequest, LogicalPreparedGeneration> {
  constructor(binding: BackendBinding, listening: Listening | OwnerListening, options: GenerationClientOptions = {}) {
    super(binding, listening, LOGICAL_GENERATION_CAPABILITY, options);
  }
}
