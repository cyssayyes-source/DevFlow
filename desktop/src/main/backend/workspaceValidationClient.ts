import type { BackendBinding } from './httpTransport.js';
import { checkContractJson } from './contractJson.js';
import { DesktopLifecycleCodec, type Listening } from './lifecycleCodec.js';
import { OwnerHandshakeCodec, type OwnerListening } from './ownerHandshakeCodec.js';
import { WorkspaceValidationCodec, WorkspaceValidationError, WORKSPACE_VALIDATION_CAPABILITY,
  VALIDATION_MAX_RESPONSE_BYTES, canonicalValidation, type ValidationSettingsResult } from './workspaceValidationCodec.js';
import type { WorkspaceValidationRequest } from '../../shared/workspaceValidation.js';

export interface WorkspaceValidationConnection {
  get(workspaceId: string, signal?: AbortSignal): Promise<ValidationSettingsResult>;
  configure(request: WorkspaceValidationRequest, signal?: AbortSignal): Promise<ValidationSettingsResult>;
}
const errors: Readonly<Record<number, readonly string[]>> = {
  401: ['AUTHENTICATION_REQUIRED'], 404: ['NOT_FOUND', 'WORKSPACE_NOT_AVAILABLE'], 405: ['METHOD_NOT_ALLOWED'],
  409: ['VALIDATION_POLICY_VERSION_CONFLICT', 'VALIDATION_INSTANCE_CHANGED', 'VALIDATION_POLICY_REQUEST_CONFLICT'],
  422: ['INVALID_REQUEST'], 500: ['INTERNAL_ERROR'], 503: ['SERVICE_UNAVAILABLE'],
};
export class WorkspaceValidationClient implements WorkspaceValidationConnection {
  readonly #codec = new WorkspaceValidationCodec();
  readonly #origin: string;
  readonly #fetch: (input: string, init: RequestInit) => Promise<Response>;
  readonly #timeout: number;
  readonly #active = new Set<AbortController>();
  #token: string;
  #retired = false;
  readonly instanceId: string;
  constructor(binding: BackendBinding, listening: Listening | OwnerListening,
    options: { readonly fetch?: (input: string, init: RequestInit) => Promise<Response>; readonly requestTimeoutMs?: number } = {}) {
    try {
      checkContractJson(binding); checkContractJson(listening);
      (listening.protocol_version === 2 ? new OwnerHandshakeCodec() : new DesktopLifecycleCodec()).validate('Listening', listening);
      if (Object.keys(binding).length !== 3 || !/^[a-f0-9]{64}$/.test(binding.token)
        || binding.host !== listening.host || binding.port !== listening.port) throw new Error();
    } catch { throw new WorkspaceValidationError('VALIDATION_BINDING_INVALID'); }
    if (!listening.compatible || !listening.capabilities.includes(WORKSPACE_VALIDATION_CAPABILITY)) throw new WorkspaceValidationError('VALIDATION_CAPABILITY_UNAVAILABLE');
    this.#timeout = options.requestTimeoutMs ?? 15000;
    if (!Number.isSafeInteger(this.#timeout) || this.#timeout < 1 || this.#timeout > 120000) throw new WorkspaceValidationError('VALIDATION_OPTIONS_INVALID');
    this.#origin = `http://${binding.host}:${binding.port}`; this.#token = binding.token;
    this.instanceId = listening.instance_id; this.#fetch = options.fetch ?? globalThis.fetch;
  }
  get(workspaceId: string, signal?: AbortSignal): Promise<ValidationSettingsResult> {
    return this.request('get', workspaceId, this.#codec.encode('GetRequest', { instance_id: this.instanceId, workspace_id: workspaceId }), signal);
  }
  async configure(request: WorkspaceValidationRequest, signal?: AbortSignal): Promise<ValidationSettingsResult> {
    const expected = structuredClone(request);
    const result = await this.request('configure', expected.workspaceId, this.#codec.encode('ConfigureRequest', {
      instance_id: this.instanceId, workspace_id: expected.workspaceId, expected_version: expected.expectedVersion,
      idempotency_key: expected.requestId, scopes: expected.scopes }), signal);
    const scopes = [...expected.scopes].sort((a, b) => a.selection.scope_id < b.selection.scope_id ? -1 : a.selection.scope_id > b.selection.scope_id ? 1 : 0);
    if (!result.record || result.record.version !== (expected.expectedVersion ?? 0) + 1
      || canonicalValidation(result.record.scopes) !== canonicalValidation(scopes)) throw new WorkspaceValidationError('VALIDATION_EVIDENCE_MISMATCH');
    return result;
  }
  retire(): void { this.#retired = true; this.#token = ''; for (const controller of this.#active) controller.abort(); }
  private async request(operation: 'get' | 'configure', workspaceId: string, body: Buffer, external?: AbortSignal): Promise<ValidationSettingsResult> {
    if (this.#retired || external?.aborted) throw new WorkspaceValidationError('VALIDATION_CLOSED');
    if (this.#active.size >= 4) throw new WorkspaceValidationError('VALIDATION_BUSY');
    const controller = new AbortController(); this.#active.add(controller);
    let timedOut = false;
    const abort = () => controller.abort(); external?.addEventListener('abort', abort, { once: true });
    const timer = setTimeout(() => { timedOut = true; controller.abort(); }, this.#timeout);
    let response: Response | undefined, reader: ReadableStreamDefaultReader<Uint8Array> | undefined;
    const cancel = () => { void reader?.cancel().catch(() => undefined); };
    controller.signal.addEventListener('abort', cancel, { once: true });
    const check = () => { if (this.#retired || controller.signal.aborted) throw new WorkspaceValidationError(timedOut ? 'VALIDATION_TIMEOUT' : 'VALIDATION_CANCELLED'); };
    try {
      const url = `${this.#origin}/workspace-validation/v1/${operation}`;
      check();
      const pending = this.#fetch(url, { method: 'POST', headers: { Accept: 'application/json',
        Authorization: `Bearer ${this.#token}`, 'Content-Type': 'application/json' }, body: Buffer.from(body),
        signal: controller.signal, redirect: 'manual', credentials: 'omit', cache: 'no-store' });
      response = await new Promise<Response>((resolve, reject) => {
        let finished = false;
        const cancelled = () => { if (!finished) { finished = true; reject(new WorkspaceValidationError('VALIDATION_CANCELLED')); } };
        controller.signal.addEventListener('abort', cancelled, { once: true });
        void pending.then((value) => { controller.signal.removeEventListener('abort', cancelled);
          if (finished) { void value.body?.cancel().catch(() => undefined); return; } finished = true; resolve(value);
        }, () => { controller.signal.removeEventListener('abort', cancelled);
          if (!finished) { finished = true; reject(new WorkspaceValidationError('VALIDATION_NETWORK_ERROR')); } });
        if (controller.signal.aborted) cancelled();
      });
      check();
      if (response.redirected || response.status >= 300 && response.status < 400 || response.url && response.url !== url) throw new WorkspaceValidationError('VALIDATION_REDIRECT_REJECTED');
      if (![200, 401, 404, 405, 409, 422, 500, 503].includes(response.status)
        || response.headers.get('content-type')?.split(';', 1)[0]?.trim().toLowerCase() !== 'application/json'
        || !response.headers.get('cache-control')?.split(',').some((value) => value.trim().toLowerCase() === 'no-store')
        || !response.body) throw new WorkspaceValidationError('VALIDATION_INVALID_RESPONSE');
      const length = response.headers.get('content-length');
      if (length !== null && (!/^\d+$/.test(length) || Number(length) > VALIDATION_MAX_RESPONSE_BYTES)) throw new WorkspaceValidationError('VALIDATION_LIMIT_EXCEEDED');
      reader = response.body.getReader(); const document = Buffer.allocUnsafe(VALIDATION_MAX_RESPONSE_BYTES); let bytes = 0;
      while (true) {
        check(); const item = await reader.read(); check(); if (item.done) break;
        if (bytes + item.value.byteLength > document.byteLength) throw new WorkspaceValidationError('VALIDATION_LIMIT_EXCEEDED');
        document.set(item.value, bytes); bytes += item.value.byteLength;
      }
      if (length !== null && Number(length) !== bytes) throw new WorkspaceValidationError('VALIDATION_INVALID_RESPONSE');
      const raw = document.subarray(0, bytes);
      if (response.status !== 200) {
        const code = this.#codec.decode('Error', raw).error_code;
        if (!errors[response.status]?.includes(code)) throw new WorkspaceValidationError('VALIDATION_INVALID_RESPONSE');
        throw new WorkspaceValidationError(code);
      }
      const result = this.#codec.decode('SettingsResult', raw);
      if (result.instance_id !== this.instanceId || result.workspace_id !== workspaceId) throw new WorkspaceValidationError('VALIDATION_EVIDENCE_MISMATCH');
      return result;
    } catch (error) { check(); if (error instanceof WorkspaceValidationError) throw error; throw new WorkspaceValidationError('VALIDATION_NETWORK_ERROR'); }
    finally {
      clearTimeout(timer); external?.removeEventListener('abort', abort); controller.signal.removeEventListener('abort', cancel);
      if (reader) { await reader.cancel().catch(() => undefined); reader.releaseLock(); } else await response?.body?.cancel().catch(() => undefined);
      this.#active.delete(controller);
    }
  }
}
