import { BoundedSseDecoder, SseProtocolError, type SseFrame } from './sse.js';
import type { WorkbenchPage, WorkbenchPageQuery, WorkspaceView } from '../../shared/workbench.js';
import type { SkillSourceRecord } from '../../shared/skillSources.js';
import { validateWorkbenchQuery, validateWorkspacePage } from './workbenchCodec.js';

type PageQuery = Readonly<{ cursor?: string; limit?: number }>;
type RunQuery = Readonly<{ tools_cursor?: string; changes_cursor?: string; validation_cursor?: string; limit?: number }>;
type InputQuery = Readonly<{ after_input_seq?: number; limit?: number }>;
type CommandOperation = 'createRun' | 'pauseRun' | 'continueRun' | 'submitGuidance' | 'answerQuestion'
  | 'cancelRun' | 'decideApproval' | 'recoverRun' | 'retryRun';

export type BackendRequest =
  | Readonly<{ operation: 'getHealth' }>
  | Readonly<{ operation: 'createWorkspace' | 'createSession'; body: unknown }>
  | Readonly<{ operation: 'listSessions'; query?: PageQuery }>
  | Readonly<{ operation: 'listMessages' | 'listArtifacts' | 'getCurrentValidation'; id: string; query?: PageQuery }>
  | Readonly<{ operation: 'getRun'; id: string; query?: RunQuery }>
  | Readonly<{ operation: 'listInputs'; id: string; query?: InputQuery }>
  | Readonly<{ operation: CommandOperation; id: string; idempotencyKey: string; body: unknown }>;

export type { SkillSourceRecord } from '../../shared/skillSources.js';
export type SkillSourceManagementRequest =
  | Readonly<{ operation: 'listSkillSources'; workspace_id: string | null; include_disabled?: boolean }>
  | Readonly<{ operation: 'registerSkillSource'; source_id: string; scope: 'user' | 'workspace';
      workspace_id: string | null; root_path: string; expected_version: number | null }>
  | Readonly<{ operation: 'setSkillSourceEnabled'; source_id: string; enabled: boolean; expected_version: number }>;

export interface RunStreamRequest {
  readonly operation: 'streamRunEvents';
  readonly id: string;
  readonly afterSequence: number;
}

export type BackendOperation = BackendRequest['operation'] | RunStreamRequest['operation'];

/** Trusted main-process configuration, supplied only after startup identity verification. */
export interface BackendBinding {
  readonly host: '127.0.0.1' | '[::1]';
  readonly port: number;
  readonly token: string;
}

/** Required production dependency: strict JSON decoding plus full frozen v2 validation.
 * The transport never substitutes its routing checks for schema or semantic validation.
 */
export interface BackendContractCodec {
  decodeJson(text: string): unknown;
  validateRequest(request: BackendRequest | RunStreamRequest): void;
  validateResponse(operation: BackendOperation, status: number, body: unknown): void;
  validateEvent(frame: SseFrame, body: unknown): void;
}

export interface BackendTransportLimits {
  readonly requestTimeoutMs: number;
  readonly streamIdleTimeoutMs: number;
  readonly maxRequestBytes: number;
  readonly maxResponseBytes: number;
  readonly maxConcurrentRequests: number;
}

interface TransportOptions {
  readonly fetch?: (input: string, init: RequestInit) => Promise<Response>;
  readonly limits?: Partial<BackendTransportLimits>;
  readonly observationProtocol?: 'frozen-v2' | 'logical-observation.v1' | 'logical-observation.v2';
}

interface Route {
  readonly method: 'GET' | 'POST';
  readonly path: string;
  readonly query?: readonly string[];
  readonly command?: boolean;
}

// The contract test checks this map against all frozen v2 operation paths/methods.
export const BACKEND_ROUTES = Object.freeze({
  getHealth: { method: 'GET', path: '/health' },
  createWorkspace: { method: 'POST', path: '/workspaces' },
  listSessions: { method: 'GET', path: '/sessions', query: ['cursor', 'limit'] },
  createSession: { method: 'POST', path: '/sessions' },
  listMessages: { method: 'GET', path: '/sessions/{id}/messages', query: ['cursor', 'limit'] },
  createRun: { method: 'POST', path: '/sessions/{id}/runs', command: true },
  getRun: { method: 'GET', path: '/runs/{id}', query: ['tools_cursor', 'changes_cursor', 'validation_cursor', 'limit'] },
  streamRunEvents: { method: 'GET', path: '/runs/{id}/events', query: ['after_seq'] },
  pauseRun: { method: 'POST', path: '/runs/{id}/pause', command: true },
  continueRun: { method: 'POST', path: '/runs/{id}/continue', command: true },
  listInputs: { method: 'GET', path: '/runs/{id}/inputs', query: ['after_input_seq', 'limit'] },
  submitGuidance: { method: 'POST', path: '/runs/{id}/inputs', command: true },
  answerQuestion: { method: 'POST', path: '/questions/{id}/answer', command: true },
  cancelRun: { method: 'POST', path: '/runs/{id}/cancel', command: true },
  decideApproval: { method: 'POST', path: '/approvals/{id}/decision', command: true },
  recoverRun: { method: 'POST', path: '/runs/{id}/recovery', command: true },
  retryRun: { method: 'POST', path: '/runs/{id}/retry', command: true },
  listArtifacts: { method: 'GET', path: '/runs/{id}/artifacts', query: ['cursor', 'limit'] },
  getCurrentValidation: { method: 'GET', path: '/runs/{id}/validation', query: ['cursor', 'limit'] },
} satisfies Record<BackendOperation, Route>);

for (const route of Object.values(BACKEND_ROUTES)) {
  if ('query' in route) Object.freeze(route.query);
  Object.freeze(route);
}

const DEFAULT_LIMITS: BackendTransportLimits = Object.freeze({
  requestTimeoutMs: 15_000,
  streamIdleTimeoutMs: 45_000,
  maxRequestBytes: 1024 * 1024,
  maxResponseBytes: 4 * 1024 * 1024,
  maxConcurrentRequests: 8,
});
const MAX_LIMITS: BackendTransportLimits = Object.freeze({
  requestTimeoutMs: 120_000,
  streamIdleTimeoutMs: 300_000,
  maxRequestBytes: 4 * 1024 * 1024,
  maxResponseBytes: 16 * 1024 * 1024,
  maxConcurrentRequests: 32,
});
const ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;
const IDEMPOTENCY_KEY = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
const STREAM_CHUNK_BYTES = 64 * 1024;

export type BackendTransportErrorCode = 'BACKEND_INVALID_REQUEST' | 'BACKEND_INVALID_RESPONSE'
  | 'BACKEND_LIMIT_EXCEEDED' | 'BACKEND_TIMEOUT' | 'BACKEND_CANCELLED' | 'BACKEND_DISCONNECTED'
  | 'BACKEND_BUSY' | 'BACKEND_NETWORK_ERROR' | 'BACKEND_REDIRECT_REJECTED' | 'BACKEND_CONSUMER_FAILED';

export class BackendTransportError extends Error {
  constructor(readonly code: BackendTransportErrorCode, readonly status?: number) {
    super(code);
    this.name = 'BackendTransportError';
  }
}

export class BackendHttpError extends Error {
  constructor(readonly status: number, readonly body: unknown) {
    super(`BACKEND_HTTP_${status}`);
    this.name = 'BackendHttpError';
  }
}

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    && (Object.getPrototypeOf(value) === Object.prototype || Object.getPrototypeOf(value) === null);
}

function invalidRequest(): never { throw new BackendTransportError('BACKEND_INVALID_REQUEST'); }

function routeRequest(request: unknown, stream: boolean): { route: Route; suffix: string } {
  if (!object(request) || typeof request.operation !== 'string' || !Object.hasOwn(BACKEND_ROUTES, request.operation)
    || (request.operation === 'streamRunEvents') !== stream) invalidRequest();
  const route: Route = BACKEND_ROUTES[request.operation as BackendOperation];
  const allowed = ['operation'];
  let path = route.path;
  if (path.includes('{id}')) {
    allowed.push('id');
    if (!('id' in request) || typeof request.id !== 'string' || !ID.test(request.id)) invalidRequest();
    path = path.replace('{id}', request.id);
  }
  if (route.method === 'POST') {
    allowed.push('body');
    if (!Object.hasOwn(request, 'body') || request.body === undefined) invalidRequest();
  }
  if (route.command) {
    allowed.push('idempotencyKey');
    if (!('idempotencyKey' in request) || typeof request.idempotencyKey !== 'string'
      || !IDEMPOTENCY_KEY.test(request.idempotencyKey)) invalidRequest();
  }
  const query = new URLSearchParams();
  if (stream) {
    allowed.push('afterSequence');
    if (typeof request.afterSequence !== 'number' || !Number.isSafeInteger(request.afterSequence) || request.afterSequence < 0) invalidRequest();
    query.set('after_seq', String(request.afterSequence));
  } else if (route.query) {
    allowed.push('query');
    if ('query' in request) {
      if (!object(request.query)) invalidRequest();
      for (const [key, value] of Object.entries(request.query)) {
        if (!route.query.includes(key)) invalidRequest();
        if (key === 'limit' || key === 'after_input_seq') {
          if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < (key === 'limit' ? 1 : 0)
            || (key === 'limit' && value > 100)) invalidRequest();
        } else if (typeof value !== 'string' || value.length === 0 || value.length > 2048) invalidRequest();
        query.set(key, String(value));
      }
    }
  }
  if (Object.keys(request).some((key) => !allowed.includes(key))) invalidRequest();
  return { route, suffix: `${path}${query.size ? `?${query}` : ''}` };
}

class Transfer {
  readonly controller = new AbortController();
  private timer: ReturnType<typeof setTimeout> | undefined;
  private failure: BackendTransportErrorCode = 'BACKEND_CANCELLED';
  private readonly onAbort = () => this.abort('BACKEND_CANCELLED');

  constructor(private readonly external: AbortSignal | undefined, timeout: number) {
    external?.addEventListener('abort', this.onAbort, { once: true });
    this.touch(timeout);
    if (external?.aborted) this.onAbort();
  }

  touch(timeout: number): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.abort('BACKEND_TIMEOUT'), timeout);
  }

  abort(code: BackendTransportErrorCode): void {
    if (this.controller.signal.aborted) return;
    this.failure = code;
    clearTimeout(this.timer);
    this.controller.abort();
  }

  check(): void {
    if (this.controller.signal.aborted) throw new BackendTransportError(this.failure);
  }

  dispose(): void {
    clearTimeout(this.timer);
    this.external?.removeEventListener('abort', this.onAbort);
  }
}

/** Main-only transport. It does not grant command permission, reconnect or retry mutations. */
export class BackendHttpTransport {
  readonly observationProtocol: 'frozen-v2' | 'logical-observation.v1' | 'logical-observation.v2';
  readonly #origin: string;
  #token: string;
  readonly #codec: BackendContractCodec;
  readonly #fetch: (input: string, init: RequestInit) => Promise<Response>;
  readonly #limits: BackendTransportLimits;
  readonly #active = new Set<Transfer>();
  #closed = false;

  constructor(binding: BackendBinding, codec: BackendContractCodec, options: TransportOptions = {}) {
    if (!object(binding) || Object.keys(binding).some((key) => !['host', 'port', 'token'].includes(key))
      || !['127.0.0.1', '[::1]'].includes(binding.host) || !Number.isSafeInteger(binding.port)
      || binding.port < 1 || binding.port > 65535 || typeof binding.token !== 'string'
      || !/^[A-Za-z0-9._~+/-]{32,4096}={0,2}$/.test(binding.token)) {
      throw new TypeError('Invalid trusted backend binding');
    }
    if (!codec || ['decodeJson', 'validateRequest', 'validateResponse', 'validateEvent'].some(
      (key) => typeof codec[key as keyof BackendContractCodec] !== 'function')) {
      throw new TypeError('A complete backend contract codec is required');
    }
    const limits = { ...DEFAULT_LIMITS, ...options.limits };
    if (Object.keys(limits).some((key) => !Object.hasOwn(DEFAULT_LIMITS, key))
      || Object.entries(limits).some(([key, value]) => !Number.isSafeInteger(value) || value < 1
        || value > MAX_LIMITS[key as keyof BackendTransportLimits])) throw new RangeError('Invalid backend transport limits');
    this.#limits = Object.freeze(limits);
    this.observationProtocol = options.observationProtocol ?? 'frozen-v2';
    if (!['frozen-v2', 'logical-observation.v1', 'logical-observation.v2'].includes(this.observationProtocol)) throw new TypeError('Invalid observation protocol');
    this.#origin = `http://${binding.host}:${binding.port}`;
    this.#token = binding.token;
    this.#codec = codec;
    this.#fetch = options.fetch ?? globalThis.fetch;
  }

  /** Cancels transport only. Safe application exit still requires runtime stop evidence. */
  disconnect(): void {
    this.#closed = true;
    this.#token = '';
    for (const transfer of this.#active) transfer.abort('BACKEND_DISCONNECTED');
  }

  async request(request: BackendRequest, options: { signal?: AbortSignal } = {}): Promise<{ status: number; body: unknown }> {
    const prepared = this.prepare(request, false);
    const operation = request.operation;
    const transfer = this.start(options.signal);
    try {
      const prefix = request.operation === 'getRun' && this.observationProtocol !== 'frozen-v2'
        ? `/logical-observation/${this.observationProtocol.split('.')[1]}` : '/api/v2';
      const response = await this.send(`${prefix}${prepared.suffix}`, prepared.init, transfer);
      const body = await this.readJson(response, transfer);
      this.validateResponse(operation, response.status, body);
      if (!response.ok) throw new BackendHttpError(response.status, body);
      return { status: response.status, body };
    } catch (error) { return this.failure(error, transfer); }
    finally { this.finish(transfer); }
  }

  async listWorkspaces(query: WorkbenchPageQuery = {}, options: { signal?: AbortSignal } = {}): Promise<WorkbenchPage<WorkspaceView>> {
    if (this.#closed) throw new BackendTransportError('BACKEND_DISCONNECTED');
    try { validateWorkbenchQuery(query); }
    catch { invalidRequest(); }
    const limit = query.limit;
    const parameters = new URLSearchParams();
    if (query.cursor !== undefined) parameters.set('cursor', query.cursor);
    if (limit !== undefined) parameters.set('limit', String(limit));
    const path = `/workbench/v1/workspaces${parameters.size ? `?${parameters}` : ''}`;
    const init: RequestInit = { method: 'GET', headers: { Accept: 'application/json', Authorization: `Bearer ${this.#token}` },
      redirect: 'manual', credentials: 'omit', cache: 'no-store' };
    const transfer = this.start(options.signal);
    try {
      const response = await this.send(path, init, transfer);
      const body = await this.readJson(response, transfer);
      if (!response.ok) {
        this.validateResponse('listSessions', response.status, body);
        throw new BackendHttpError(response.status, body);
      }
      if (response.status !== 200) throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
      try {
        validateWorkspacePage(body);
        if (limit !== undefined && body.items.length > limit) throw new Error();
      } catch { throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status); }
      return body;
    } catch (error) { return this.failure(error, transfer); }
    finally { this.finish(transfer); }
  }

  /** Main-only Skill management. Paths must come from a consumed native folder selection. */
  async manageSkillSources(request: SkillSourceManagementRequest, options: { signal?: AbortSignal } = {}):
    Promise<Readonly<{ sources?: readonly SkillSourceRecord[]; source?: SkillSourceRecord }>> {
    if (this.#closed) throw new BackendTransportError('BACKEND_DISCONNECTED');
    let method: 'GET' | 'POST';
    let path: string;
    let body: object | undefined;
    if (request.operation === 'listSkillSources') {
      if (request.workspace_id !== null && !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(request.workspace_id)) invalidRequest();
      if (request.include_disabled !== undefined && typeof request.include_disabled !== 'boolean') invalidRequest();
      method = 'GET';
      const query = [request.workspace_id === null ? '' : 'workspace_id=' + encodeURIComponent(request.workspace_id),
        request.include_disabled ? 'include_disabled=1' : ''].filter(Boolean).join('&');
      path = '/api/v2/skills/sources' + (query ? '?' + query : '');
    } else if (request.operation === 'registerSkillSource') {
      if (!/^[A-Za-z0-9_-]{1,64}$/.test(request.source_id) || !['user', 'workspace'].includes(request.scope)
        || request.scope === 'user' && request.workspace_id !== null
        || request.scope === 'workspace' && (typeof request.workspace_id !== 'string'
          || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(request.workspace_id))
        || typeof request.root_path !== 'string' || request.root_path.length < 3 || request.root_path.length > 32767
        || request.expected_version !== null && (!Number.isSafeInteger(request.expected_version) || request.expected_version < 1)) invalidRequest();
      method = 'POST';
      path = '/api/v2/skills/sources/register';
      body = { source_id: request.source_id, scope: request.scope, workspace_id: request.workspace_id,
        root_path: request.root_path, expected_version: request.expected_version };
    } else if (request.operation === 'setSkillSourceEnabled') {
      if (!/^[A-Za-z0-9_-]{1,64}$/.test(request.source_id) || typeof request.enabled !== 'boolean'
        || !Number.isSafeInteger(request.expected_version) || request.expected_version < 1) invalidRequest();
      method = 'POST';
      path = '/api/v2/skills/sources/set-enabled';
      body = { source_id: request.source_id, enabled: request.enabled, expected_version: request.expected_version };
    } else invalidRequest();

    const headers: Record<string, string> = { Accept: 'application/json', Authorization: 'Bearer ' + this.#token };
    let encoded: string | undefined;
    if (body !== undefined) {
      encoded = JSON.stringify(body);
      if (Buffer.byteLength(encoded, 'utf8') > 8192) throw new BackendTransportError('BACKEND_LIMIT_EXCEEDED');
      headers['Content-Type'] = 'application/json';
    }
    const transfer = this.start(options.signal);
    try {
      const response = await this.send(path, { method, headers, body: encoded, redirect: 'manual',
        credentials: 'omit', cache: 'no-store' }, transfer);
      const value = await this.readJson(response, transfer);
      if (!response.ok) {
        if (!object(value) || typeof value.error_code !== 'string') {
          throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
        }
        throw new BackendHttpError(response.status, value);
      }
      const parseSource = (item: unknown): SkillSourceRecord => {
        if (!object(item) || Object.keys(item).sort().join(',') !==
          'config_version,enabled,root_name,scope,source_id,workspace_id'
          || typeof item.source_id !== 'string' || !/^[A-Za-z0-9_-]{1,64}$/.test(item.source_id)
          || (item.scope !== 'user' && item.scope !== 'workspace')
          || !(item.workspace_id === null || typeof item.workspace_id === 'string')
          || typeof item.root_name !== 'string' || !item.root_name || item.root_name.length > 255
          || typeof item.enabled !== 'boolean' || typeof item.config_version !== 'number'
          || !Number.isSafeInteger(item.config_version) || item.config_version < 1) {
          throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
        }
        return Object.freeze({ source_id: item.source_id, scope: item.scope, workspace_id: item.workspace_id,
          root_name: item.root_name, enabled: item.enabled, config_version: item.config_version });
      };
      if (!object(value)) throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
      if (request.operation === 'listSkillSources') {
        if (Object.keys(value).length !== 1 || !Array.isArray(value.sources)) throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
        const sources = value.sources.map((item) => parseSource(item));
        if (sources.some((item) => (!request.include_disabled && !item.enabled)
          || item.scope === 'workspace' && (request.workspace_id === null || item.workspace_id !== request.workspace_id))) {
          throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
        }
        return Object.freeze({ sources: Object.freeze(sources) });
      }
      if (Object.keys(value).length !== 1 || !Object.hasOwn(value, 'source')) throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
      const source = parseSource(value.source);
      if (source.source_id !== request.source_id) throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
      return Object.freeze({ source });
    } catch (error) { return this.failure(error, transfer); }
    finally { this.finish(transfer); }
  }

  /** The synchronous consumer is called in order with one fully validated event at a time. */
  async streamEvents(request: RunStreamRequest, onEvent: (frame: SseFrame, body: unknown) => void,
    options: { signal?: AbortSignal; onOpen?: () => void } = {}): Promise<void> {
    const prepared = this.prepare(request, true);
    const runId = request.id;
    if (typeof onEvent !== 'function') invalidRequest();
    const transfer = this.start(options.signal);
    const decoder = new BoundedSseDecoder({ maxChunkBytes: STREAM_CHUNK_BYTES });
    try {
      const prefix = this.observationProtocol !== 'frozen-v2' ? `/logical-observation/${this.observationProtocol.split('.')[1]}` : '/api/v2';
      const response = await this.send(`${prefix}${prepared.suffix}`, prepared.init, transfer);
      if (!response.ok) {
        const body = await this.readJson(response, transfer);
        this.validateResponse('streamRunEvents', response.status, body);
        throw new BackendHttpError(response.status, body);
      }
      if (response.status !== 200 || this.mediaType(response) !== 'text/event-stream' || !response.body) {
        await response.body?.cancel().catch(() => undefined);
        throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
      }
      transfer.touch(this.#limits.streamIdleTimeoutMs);
      try {
        const result: unknown = options.onOpen?.();
        if (result !== undefined) {
          void Promise.resolve(result).catch(() => undefined);
          throw new Error();
        }
      } catch {
        await response.body.cancel().catch(() => undefined);
        throw new BackendTransportError('BACKEND_CONSUMER_FAILED');
      }
      await this.readBody(response, transfer, (chunk) => {
        transfer.touch(this.#limits.streamIdleTimeoutMs);
        // Fetch may deliver arbitrarily sized chunks. Never pass those directly to the decoder.
        for (let offset = 0; offset < chunk.byteLength; offset += STREAM_CHUNK_BYTES) {
          const frames = decoder.push(chunk.subarray(offset, offset + STREAM_CHUNK_BYTES));
          for (const frame of frames) {
            transfer.check();
            let body: unknown;
            try {
              body = this.#codec.decodeJson(frame.data);
              this.#codec.validateEvent(frame, body);
              if (!object(body) || body.run_id !== runId) throw new Error();
            } catch { throw new BackendTransportError('BACKEND_INVALID_RESPONSE'); }
            try {
              const result: unknown = onEvent(frame, body);
              if (result !== undefined) {
                // Prevent an accidentally async consumer from leaking an unhandled rejection.
                void Promise.resolve(result).catch(() => undefined);
                throw new Error();
              }
            } catch { throw new BackendTransportError('BACKEND_CONSUMER_FAILED'); }
          }
        }
      });
      decoder.finish();
    } catch (error) { this.failure(error, transfer); }
    finally { decoder.close(); this.finish(transfer); }
  }

  private prepare(request: BackendRequest | RunStreamRequest, stream: boolean): { suffix: string; init: RequestInit } {
    if (this.#closed) throw new BackendTransportError('BACKEND_DISCONNECTED');
    const { route, suffix } = routeRequest(request, stream);
    try { this.#codec.validateRequest(request); }
    catch { invalidRequest(); }
    const headers: Record<string, string> = {
      Accept: stream ? 'text/event-stream' : 'application/json',
      Authorization: `Bearer ${this.#token}`,
    };
    let body: string | undefined;
    if ('body' in request) {
      try { body = JSON.stringify(request.body); }
      catch { invalidRequest(); }
      if (body === undefined) invalidRequest();
      if (Buffer.byteLength(body, 'utf8') > this.#limits.maxRequestBytes) throw new BackendTransportError('BACKEND_LIMIT_EXCEEDED');
      headers['Content-Type'] = 'application/json';
    }
    if (route.command && 'idempotencyKey' in request) {
      headers['Idempotency-Key'] = request.idempotencyKey;
      headers['X-DevFlow-HITL-Version'] = '1';
    }
    return { suffix, init: { method: route.method, headers, body, redirect: 'manual', credentials: 'omit', cache: 'no-store' } };
  }

  private start(signal?: AbortSignal): Transfer {
    if (this.#active.size >= this.#limits.maxConcurrentRequests) throw new BackendTransportError('BACKEND_BUSY');
    const transfer = new Transfer(signal, this.#limits.requestTimeoutMs);
    this.#active.add(transfer);
    return transfer;
  }

  private finish(transfer: Transfer): void {
    transfer.dispose();
    this.#active.delete(transfer);
  }

  private async send(path: string, init: RequestInit, transfer: Transfer): Promise<Response> {
    transfer.check();
    const url = `${this.#origin}${path}`;
    const response = await this.#fetch(url, { ...init, signal: transfer.controller.signal });
    try {
      transfer.check();
      if (response.redirected || (response.status >= 300 && response.status < 400)) {
        throw new BackendTransportError('BACKEND_REDIRECT_REJECTED', response.status);
      }
      if (response.url && response.url !== url) throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
      return response;
    } catch (error) {
      await response.body?.cancel().catch(() => undefined);
      throw error;
    }
  }

  private mediaType(response: Response): string {
    return (response.headers.get('Content-Type') ?? '').split(';', 1)[0].trim().toLowerCase();
  }

  private async readJson(response: Response, transfer: Transfer): Promise<unknown> {
    const length = response.headers.get('Content-Length');
    if (length !== null && (!/^[0-9]+$/.test(length) || Number(length) > this.#limits.maxResponseBytes)) {
      await response.body?.cancel().catch(() => undefined);
      throw new BackendTransportError('BACKEND_LIMIT_EXCEEDED', response.status);
    }
    if (this.mediaType(response) !== 'application/json' || !response.body) {
      await response.body?.cancel().catch(() => undefined);
      throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
    }
    const decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
    let total = 0;
    let text = '';
    await this.readBody(response, transfer, (chunk) => {
      total += chunk.byteLength;
      if (total > this.#limits.maxResponseBytes) throw new BackendTransportError('BACKEND_LIMIT_EXCEEDED', response.status);
      try { text += decoder.decode(chunk, { stream: true }); }
      catch { throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status); }
    });
    try { return this.#codec.decodeJson(text + decoder.decode()); }
    catch { throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status); }
  }

  private async readBody(response: Response, transfer: Transfer, consume: (chunk: Uint8Array) => void): Promise<void> {
    if (!response.body) throw new BackendTransportError('BACKEND_INVALID_RESPONSE', response.status);
    const reader = response.body.getReader();
    const cancel = () => { void reader.cancel().catch(() => undefined); };
    const signal = transfer.controller.signal;
    signal.addEventListener('abort', cancel, { once: true });
    let completed = false;
    try {
      while (true) {
        transfer.check();
        const { value, done } = await reader.read();
        transfer.check();
        if (done) { completed = true; break; }
        consume(value);
      }
    } finally {
      signal.removeEventListener('abort', cancel);
      if (!completed) await reader.cancel().catch(() => undefined);
      reader.releaseLock();
    }
  }

  private validateResponse(operation: BackendOperation, status: number, body: unknown): void {
    try { this.#codec.validateResponse(operation, status, body); }
    catch { throw new BackendTransportError('BACKEND_INVALID_RESPONSE', status); }
  }

  private failure(error: unknown, transfer: Transfer): never {
    transfer.check();
    if (error instanceof BackendTransportError || error instanceof BackendHttpError) throw error;
    if (error instanceof SseProtocolError) {
      throw new BackendTransportError(error.code === 'SSE_LIMIT_EXCEEDED' ? 'BACKEND_LIMIT_EXCEEDED' : 'BACKEND_INVALID_RESPONSE');
    }
    throw new BackendTransportError('BACKEND_NETWORK_ERROR');
  }
}
