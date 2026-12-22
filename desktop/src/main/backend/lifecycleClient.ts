import { BackendHttpTransport, type BackendBinding } from './httpTransport.js';
import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { DesktopGenerationClient, LogicalDesktopGenerationClient } from './generationClient.js';
import { DesktopProfilesClient, LogicalDesktopProfileClient, CombinedDesktopProfileClient, CompactionDesktopProfileClient } from './profileClient.js';
import { LocalIndexClient } from './localIndexClient.js';
import { WorkspaceValidationClient } from './workspaceValidationClient.js';
import { MEMORY_CANDIDATES_CAPABILITY, memoryCandidateTransfer } from './memoryCandidates.js';
import type { MemoryCandidateResult } from '../../shared/memoryCandidates.js';
import { LogicalObservationCodec, LOGICAL_OBSERVATION_CAPABILITY, LOGICAL_OBSERVATION_V2_CAPABILITY } from './logicalObservationCodec.js';
import { lifecycleSchema } from './lifecycleContracts.generated.js';
import type { OwnerListening } from './ownerHandshakeCodec.js';
import { DesktopLifecycleCodec, LifecycleError, freezeLifecycle, type LifecycleKind, type LifecycleErrorDocument, type Listening,
  type ProjectionPage, type ProjectionReadRequest, type Readiness, type ShutdownRequest, type ShutdownStatus } from './lifecycleCodec.js';

export interface LifecycleClientOptions {
  readonly fetch?: (input: string, init: RequestInit) => Promise<Response>;
  readonly requestTimeoutMs?: number;
}

const MAX_RESPONSE_BYTES = 4 * 1024 * 1024;
const http = lifecycleSchema['x-devflow-http'];
const errorStatuses: Readonly<Record<string, readonly string[]>> = http.error_statuses;
function route(method: 'GET' | 'POST', response: string): string {
  const routes = lifecycleSchema['x-devflow-http'].routes.filter((item) => item.method === method && item.response === response);
  if (routes.length !== 1) throw new LifecycleError('LIFECYCLE_ROUTE_UNAVAILABLE');
  return routes[0]!.path;
}

/** Main-only client. Constructed by StartupHandshake after pipe/process and HMAC verification. */
export class DesktopLifecycleClient {
  readonly #codec: DesktopLifecycleCodec;
  readonly #origin: string;
  readonly #host: BackendBinding['host'];
  readonly #port: number;
  #token: string;
  readonly #fetch: (input: string, init: RequestInit) => Promise<Response>;
  readonly #timeoutMs: number;
  readonly #active = new Set<AbortController>();
  #backendTransport: BackendHttpTransport | undefined;
  #logicalObservationTransport: BackendHttpTransport | undefined;
  #generationClient: DesktopGenerationClient | undefined;
  #logicalGenerationClient: LogicalDesktopGenerationClient | undefined;
  #profilesClient: DesktopProfilesClient | undefined;
  #logicalProfilesClient: LogicalDesktopProfileClient | undefined;
  #compactionProfilesClient: CompactionDesktopProfileClient | undefined;
  #combinedProfilesClient: CombinedDesktopProfileClient | undefined;
  #localIndexClient: LocalIndexClient | undefined;
  #workspaceValidationClient: WorkspaceValidationClient | undefined;
  #retired = false;
  #closed = false;
  #healthRevision = -1;
  #shutdownId: string | undefined;
  #shutdownPending = false;
  #safeToExit = false;
  readonly listening: Listening | OwnerListening;

  constructor(binding: BackendBinding, listening: Listening | OwnerListening, codec: DesktopLifecycleCodec, options: LifecycleClientOptions = {}) {
    codec.validate('Listening', listening);
    if (!/^[0-9a-f]{64}$/.test(binding.token) || binding.host !== listening.host || binding.port !== listening.port) {
      throw new LifecycleError('HANDSHAKE_BINDING_MISMATCH');
    }
    this.#timeoutMs = options.requestTimeoutMs ?? 15_000;
    if (!Number.isSafeInteger(this.#timeoutMs) || this.#timeoutMs < 1 || this.#timeoutMs > 120_000) throw new RangeError('Invalid lifecycle request timeout');
    this.#codec = codec;
    this.#host = binding.host;
    this.#port = binding.port;
    this.#origin = `http://${binding.host}:${binding.port}`;
    this.#token = binding.token;
    this.#fetch = options.fetch ?? globalThis.fetch;
    this.listening = freezeLifecycle(structuredClone(listening));
  }

  createBackendTransport(): BackendHttpTransport {
    this.checkOpen();
    const { versions } = this.listening;
    if (!this.listening.compatible || versions.api !== 2 || versions.event !== 2
      || versions.hitl !== 1 || versions.question !== 1) throw new LifecycleError('PROTOCOL_INCOMPATIBLE');
    if (this.#backendTransport) return this.#backendTransport;
    const transport = new BackendHttpTransport({ host: this.#host, port: this.#port, token: this.#token },
      new FrozenV2BackendContractCodec(), { fetch: this.#fetch });
    this.#backendTransport = transport;
    return transport;
  }

  createGenerationClient(): DesktopGenerationClient {
    this.checkOpen();
    if (this.#generationClient) return this.#generationClient;
    const client = new DesktopGenerationClient({ host: this.#host, port: this.#port, token: this.#token },
      this.listening, { fetch: this.#fetch, requestTimeoutMs: this.#timeoutMs });
    this.#generationClient = client;
    return client;
  }

  createLogicalObservationTransport(): BackendHttpTransport {
    this.checkOpen();
    const { versions } = this.listening;
    if (!this.listening.compatible || versions.api !== 2 || versions.event !== 2
      || versions.hitl !== 1 || versions.question !== 1) throw new LifecycleError('PROTOCOL_INCOMPATIBLE');
    const protocol = this.listening.capabilities.includes(LOGICAL_OBSERVATION_V2_CAPABILITY)
      ? LOGICAL_OBSERVATION_V2_CAPABILITY : LOGICAL_OBSERVATION_CAPABILITY;
    if (!this.listening.capabilities.includes(protocol)) throw new LifecycleError('OBSERVATION_CAPABILITY_UNAVAILABLE');
    if (this.#logicalObservationTransport) return this.#logicalObservationTransport;
    this.#logicalObservationTransport = new BackendHttpTransport({ host: this.#host, port: this.#port, token: this.#token },
      new LogicalObservationCodec(protocol), { fetch: this.#fetch, observationProtocol: protocol });
    return this.#logicalObservationTransport;
  }

  createProfilesClient(): DesktopProfilesClient {
    this.checkOpen();
    if (this.#profilesClient) return this.#profilesClient;
    const client = new DesktopProfilesClient({ host: this.#host, port: this.#port, token: this.#token },
      this.listening, { fetch: this.#fetch, requestTimeoutMs: this.#timeoutMs });
    this.#profilesClient = client;
    return client;
  }

  createLogicalGenerationClient(): LogicalDesktopGenerationClient {
    this.checkOpen();
    if (this.#logicalGenerationClient) return this.#logicalGenerationClient;
    const client = new LogicalDesktopGenerationClient({ host: this.#host, port: this.#port, token: this.#token },
      this.listening, { fetch: this.#fetch, requestTimeoutMs: this.#timeoutMs });
    this.#logicalGenerationClient = client;
    return client;
  }

  createLogicalProfilesClient(): LogicalDesktopProfileClient {
    this.checkOpen();
    if (this.#logicalProfilesClient) return this.#logicalProfilesClient;
    const client = new LogicalDesktopProfileClient({ host: this.#host, port: this.#port, token: this.#token },
      this.listening, { fetch: this.#fetch, requestTimeoutMs: this.#timeoutMs });
    this.#logicalProfilesClient = client;
    return client;
  }

  createCompactionProfilesClient(): CompactionDesktopProfileClient {
    this.checkOpen();
    return this.#compactionProfilesClient ??= new CompactionDesktopProfileClient(
      { host: this.#host, port: this.#port, token: this.#token }, this.listening,
      { fetch: this.#fetch, requestTimeoutMs: this.#timeoutMs });
  }

  createCombinedProfilesClient(): CombinedDesktopProfileClient {
    this.checkOpen();
    if (this.#combinedProfilesClient) return this.#combinedProfilesClient;
    const client = new CombinedDesktopProfileClient({ host: this.#host, port: this.#port, token: this.#token },
      this.listening, { fetch: this.#fetch, requestTimeoutMs: this.#timeoutMs });
    this.#combinedProfilesClient = client;
    return client;
  }

  createLocalIndexClient(): LocalIndexClient {
    this.checkOpen();
    return this.#localIndexClient ??= new LocalIndexClient({ host: this.#host, port: this.#port, token: this.#token },
      this.listening, { fetch: this.#fetch, requestTimeoutMs: this.#timeoutMs });
  }

  createWorkspaceValidationClient(): WorkspaceValidationClient {
    this.checkOpen();
    return this.#workspaceValidationClient ??= new WorkspaceValidationClient({ host: this.#host, port: this.#port, token: this.#token },
      this.listening, { fetch: this.#fetch, requestTimeoutMs: this.#timeoutMs });
  }

  async manageMemoryCandidates(input: unknown, signal: AbortSignal): Promise<MemoryCandidateResult> {
    if (!this.listening.compatible || !this.listening.capabilities.includes(MEMORY_CANDIDATES_CAPABILITY)) {
      return { ok: false, code: 'MEMORY_UNAVAILABLE' };
    }
    let transfer: ReturnType<typeof memoryCandidateTransfer>;
    try { transfer = memoryCandidateTransfer(input, this.listening.instance_id); }
    catch { return { ok: false, code: 'INVALID_REQUEST' }; }
    try {
      const result = await this.exchange('POST', transfer.path, transfer.body, signal, transfer.decode);
      this.checkOpen();
      return result;
    }
    catch { return { ok: false, code: 'MEMORY_UNAVAILABLE', uncertain: transfer.write }; }
  }

  async readiness(signal?: AbortSignal): Promise<Readiness> {
    const state = await this.request('GET', route('GET', 'Readiness'), 'Readiness', undefined, signal) as Readiness;
    if (state.instance_id !== this.listening.instance_id || state.compatible !== this.listening.compatible
      || state.health_revision < this.#healthRevision || (this.#shutdownId !== undefined && state.phase !== 'stopping')) {
      throw new LifecycleError('LIFECYCLE_EVIDENCE_MISMATCH');
    }
    this.#healthRevision = state.health_revision;
    return state;
  }

  async requestShutdown(requestId: string, signal?: AbortSignal): Promise<ShutdownStatus> {
    const body: ShutdownRequest = { protocol_version: 1, request_id: requestId, action: 'cancel_and_exit' };
    this.#codec.validate('ShutdownRequest', body);
    this.checkOpen();
    if (this.#shutdownId !== undefined && this.#shutdownId !== requestId) throw new LifecycleError('SHUTDOWN_ALREADY_REQUESTED');
    if (this.#shutdownPending) throw new LifecycleError('LIFECYCLE_BUSY');
    if (signal?.aborted) throw new LifecycleError('LIFECYCLE_CANCELLED');
    // Keep the ID after network failure because backend acceptance may be unknown.
    this.#shutdownId = requestId;
    this.#shutdownPending = true;
    try {
      const result = await this.request('POST', route('POST', 'ShutdownStatus'), 'ShutdownStatus',
        this.#codec.encode('ShutdownRequest', body), signal) as ShutdownStatus;
      return this.shutdownEvidence(result);
    } finally { this.#shutdownPending = false; }
  }

  async shutdownStatus(signal?: AbortSignal): Promise<ShutdownStatus> {
    if (this.#shutdownId === undefined) throw new LifecycleError('SHUTDOWN_NOT_REQUESTED');
    const result = await this.request('GET', route('GET', 'ShutdownStatus'), 'ShutdownStatus', undefined, signal) as ShutdownStatus;
    return this.shutdownEvidence(result);
  }

  async readProjection(request: ProjectionReadRequest, signal?: AbortSignal): Promise<ProjectionPage> {
    this.#codec.validate('ProjectionReadRequest', request);
    const expected = structuredClone(request);
    const path = route('GET', 'ProjectionPage').replace('{run_id}', expected.run_id).replace('{artifact_id}', expected.artifact_id);
    const query = new URLSearchParams({ sha256: expected.sha256, offset: String(expected.offset), limit: String(expected.limit) });
    const page = await this.request('GET', `${path}?${query}`, 'ProjectionPage', undefined, signal) as ProjectionPage;
    if (page.run_id !== expected.run_id || page.artifact_id !== expected.artifact_id || page.sha256 !== expected.sha256
      || page.offset !== expected.offset || [...page.text].length > expected.limit) throw new LifecycleError('LIFECYCLE_EVIDENCE_MISMATCH');
    return page;
  }

  /** Transport disposal only. The caller must separately obtain safe shutdown evidence. */
  close(): void {
    this.#closed = true;
    this.retire();
    for (const controller of this.#active) controller.abort();
  }

  /** Root exit revokes new requests; already received shutdown evidence may still be draining. */
  retire(): void {
    this.#retired = true;
    this.#token = '';
    this.#backendTransport?.disconnect();
    this.#backendTransport = undefined;
    this.#logicalObservationTransport?.disconnect();
    this.#logicalObservationTransport = undefined;
    this.#generationClient?.retire();
    this.#logicalGenerationClient?.retire();
    this.#profilesClient?.retire();
    this.#logicalProfilesClient?.retire();
    this.#compactionProfilesClient?.retire();
    this.#combinedProfilesClient?.retire();
    this.#localIndexClient?.retire();
    this.#workspaceValidationClient?.retire();
  }

  private shutdownEvidence(result: ShutdownStatus): ShutdownStatus {
    if (result.instance_id !== this.listening.instance_id || result.request_id !== this.#shutdownId
      || (this.#safeToExit && !result.safe_to_exit)) throw new LifecycleError('LIFECYCLE_EVIDENCE_MISMATCH');
    this.#safeToExit = result.safe_to_exit;
    return result;
  }

  private checkOpen(): void {
    if (this.#closed || this.#retired) throw new LifecycleError('LIFECYCLE_CLOSED');
  }

  private request(method: 'GET' | 'POST', path: string, kind: LifecycleKind, body?: Uint8Array,
    external?: AbortSignal): Promise<unknown> {
    return this.exchange(method, path, body, external, (status, document) => {
      const success = status === http.success_status;
      const errors = errorStatuses[String(status)];
      if (!success && errors === undefined) throw new LifecycleError('LIFECYCLE_INVALID_RESPONSE');
      const value = this.#codec.decode(success ? kind : http.error_response, document);
      if (success) return value;
      const error = value as LifecycleErrorDocument;
      if (!errors!.includes(error.error_code)) throw new LifecycleError('LIFECYCLE_INVALID_RESPONSE');
      throw new LifecycleError(error.error_code);
    });
  }

  private async exchange<T>(method: 'GET' | 'POST', path: string, body: Uint8Array | undefined,
    external: AbortSignal | undefined, decode: (status: number, document: Uint8Array) => T): Promise<T> {
    this.checkOpen();
    if (external?.aborted) throw new LifecycleError('LIFECYCLE_CANCELLED');
    if (this.#active.size >= 4) throw new LifecycleError('LIFECYCLE_BUSY');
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
      if (this.#closed) throw new LifecycleError('LIFECYCLE_CLOSED');
      if (controller.signal.aborted) throw new LifecycleError(timedOut ? 'LIFECYCLE_TIMEOUT' : 'LIFECYCLE_CANCELLED');
    };
    try {
      const url = `${this.#origin}${path}`;
      const headers: Record<string, string> = { Accept: 'application/json', Authorization: `Bearer ${this.#token}` };
      if (body) headers['Content-Type'] = 'application/json';
      check();
      response = await this.#fetch(url, { method, headers, body: body ? Buffer.from(body) : undefined,
        signal: controller.signal, redirect: 'manual', credentials: 'omit', cache: 'no-store' });
      check();
      if (response.redirected || (response.status >= 300 && response.status < 400) || (response.url && response.url !== url)) {
        throw new LifecycleError('LIFECYCLE_REDIRECT_REJECTED');
      }
      if (response.headers.get('content-type')?.split(';', 1)[0]?.trim().toLowerCase() !== http.content_type
        || !response.headers.get('cache-control')?.split(',').some((value) => value.trim().toLowerCase() === 'no-store')
        || !response.body) throw new LifecycleError('LIFECYCLE_INVALID_RESPONSE');
      const length = response.headers.get('content-length');
      if (length !== null && (!/^\d+$/.test(length) || Number(length) > MAX_RESPONSE_BYTES)) throw new LifecycleError('LIFECYCLE_LIMIT_EXCEEDED');
      reader = response.body.getReader();
      // Fixed byte capacity also bounds memory when a peer delivers one-byte chunks.
      const document = Buffer.allocUnsafe(MAX_RESPONSE_BYTES);
      let bytes = 0;
      while (true) {
        check();
        const result = await reader.read();
        check();
        if (result.done) break;
        if (bytes + result.value.byteLength > MAX_RESPONSE_BYTES) throw new LifecycleError('LIFECYCLE_LIMIT_EXCEEDED');
        document.set(result.value, bytes);
        bytes += result.value.byteLength;
      }
      if (length !== null && Number(length) !== bytes) throw new LifecycleError('LIFECYCLE_INVALID_RESPONSE');
      return decode(response.status, document.subarray(0, bytes));
    } catch (error) {
      check();
      if (error instanceof LifecycleError) throw error;
      throw new LifecycleError('LIFECYCLE_NETWORK_ERROR');
    } finally {
      clearTimeout(timer);
      external?.removeEventListener('abort', abort);
      controller.signal.removeEventListener('abort', cancelReader);
      if (reader) { await reader.cancel().catch(() => undefined); reader.releaseLock(); }
      else await response?.body?.cancel().catch(() => undefined);
      this.#active.delete(controller);
    }
  }
}
