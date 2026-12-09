import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { LogicalObservationCodec } from './logicalObservationCodec.js';
import type { AccountingEvent } from '../../shared/accountingDocuments.js';
import { BackendHttpError, BackendTransportError, type BackendHttpTransport } from './httpTransport.js';
import { appendMessageText, RunEventCursor, type EventIdentity, type MessageTextDelta } from './runProjection.js';

import type { RunSelection, RunSnapshotView, RunStoreState } from '../../shared/runProjection.js';
export type { RunSelection, RunSnapshotView, RunStoreState } from '../../shared/runProjection.js';

interface RunEvent extends EventIdentity {
  readonly payload: MessageTextDelta & Readonly<Record<string, unknown>>;
}

interface StoreOptions {
  readonly retryDelayMs?: number;
  readonly maxRetryDelayMs?: number;
  readonly maxFailures?: number;
  readonly refreshDelayMs?: number;
}

export type RunObservationTransport = Pick<BackendHttpTransport, 'request' | 'streamEvents'> & Partial<Pick<BackendHttpTransport, 'observationProtocol'>>;
type Transport = RunObservationTransport;
type Listener = (state: RunStoreState) => void;
const terminal = new Set(['succeeded', 'failed', 'cancelled']);
const provenance = ['context_revision', 'based_input_seq', 'source_model_step_id',
  'source_attempt_id', 'source_input_entry_id', 'usage_class', 'superseded_reason'] as const;

function freeze<T>(value: T): T {
  if (value && typeof value === 'object' && !Object.isFrozen(value)) {
    for (const child of Object.values(value)) freeze(child);
    Object.freeze(value);
  }
  return value;
}

function delay(milliseconds: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const finish = () => {
      clearTimeout(timer);
      signal.removeEventListener('abort', finish);
      resolve();
    };
    const timer = setTimeout(finish, milliseconds);
    signal.addEventListener('abort', finish, { once: true });
    if (signal.aborted) finish();
  });
}

function fault(error: unknown): string {
  if (error instanceof BackendHttpError) return `BACKEND_HTTP_${error.status}`;
  if (error instanceof BackendTransportError) return error.code;
  return 'BACKEND_INVALID_RESPONSE';
}

/** One bounded snapshot and one subscription per selection. No commands or business transitions. */
export class RunStore {
  #transport: Transport;
  #alternative: Transport | undefined;
  #selectionFault = false;
  #codec: FrozenV2BackendContractCodec | LogicalObservationCodec;
  #cursor: RunEventCursor;
  readonly #listeners = new Set<{ listener: Listener }>();
  readonly #options: Required<StoreOptions>;
  #state: RunStoreState;
  #lifetime: AbortController | undefined;
  #transfer: AbortController | undefined;
  #task: Promise<void> | undefined;
  #generation = 0;
  #minimumSequence = 0;
  #minimumVersion = 1;
  #refreshRequested = false;
  #closed = false;

  constructor(selection: RunSelection, transport: Transport, options: StoreOptions = {}, alternative?: Transport) {
    if (Object.keys(selection).some((key) => !['runId', 'sessionId', 'workspaceId'].includes(key))
      || [selection.runId, selection.sessionId, selection.workspaceId].some(
        (id) => typeof id !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(id))) {
      throw new TypeError('Invalid Run selection');
    }
    this.#options = { retryDelayMs: 500, maxRetryDelayMs: 15_000, maxFailures: 6, refreshDelayMs: 100, ...options };
    const ceilings: Required<StoreOptions> = { retryDelayMs: 30_000, maxRetryDelayMs: 60_000, maxFailures: 20, refreshDelayMs: 1000 };
    if (Object.entries(this.#options).some(([key, value]) => !Object.hasOwn(ceilings, key)
      || !Number.isSafeInteger(value) || value < 1 || value > ceilings[key as keyof StoreOptions])
      || this.#options.retryDelayMs > this.#options.maxRetryDelayMs) throw new RangeError('Invalid Run store limits');
    this.#transport = transport;
    if (alternative && (alternative.observationProtocol ?? 'frozen-v2') === (transport.observationProtocol ?? 'frozen-v2')) {
      throw new TypeError('Distinct observation protocols required');
    }
    this.#alternative = alternative;
    this.#codec = transport.observationProtocol && transport.observationProtocol !== 'frozen-v2'
      ? new LogicalObservationCodec(transport.observationProtocol) : new FrozenV2BackendContractCodec();
    this.#cursor = new RunEventCursor(selection.runId, transport.observationProtocol);
    this.#state = freeze({ selection: { ...selection }, snapshot: null, connection: 'idle', stale: true, error: null });
  }

  get state(): RunStoreState { return this.#state; }
  get transport(): Transport | undefined { return this.#state.snapshot ? this.#transport : undefined; }

  subscribe(listener: Listener): () => void {
    if (this.#closed) throw new Error('RUN_STORE_CLOSED');
    if (typeof listener !== 'function') throw new TypeError('Listener required');
    if (this.#listeners.size >= 32) throw new Error('RUN_STORE_LISTENER_LIMIT');
    const entry = { listener };
    this.#listeners.add(entry);
    try { listener(this.#state); }
    catch { this.#listeners.delete(entry); throw new Error('RUN_STORE_LISTENER_FAILED'); }
    this.start();
    return () => {
      this.#listeners.delete(entry);
      if (!this.#listeners.size) this.stop();
    };
  }

  /** Refresh after a receipt; it never replays the command that produced that receipt. */
  refresh(): void {
    if (this.#closed) return;
    this.#refreshRequested = true;
    this.#cursor.requireSnapshot('initial');
    this.#transfer?.abort();
    this.publish({ connection: 'refreshing', stale: true, error: null });
    this.start();
  }

  /** Explicit retry after checking health/capabilities or restoring the connection. */
  retry(): void { this.refresh(); }

  async close(): Promise<void> {
    if (this.#closed) { await this.#task; return; }
    this.#closed = true;
    this.stop();
    this.publish({ connection: 'closed', stale: true });
    this.#listeners.clear();
    await this.#task;
  }

  private start(): void {
    if (this.#task || this.#closed || !this.#listeners.size) return;
    const lifetime = new AbortController();
    this.#lifetime = lifetime;
    const generation = ++this.#generation;
    // Defer callbacks until #task owns the loop, including synchronous test transports.
    this.#task = Promise.resolve().then(() => this.pump(generation, lifetime.signal)).finally(() => {
      this.#task = undefined;
      this.#transfer = undefined;
      if (!this.#closed && this.#listeners.size && (lifetime.signal.aborted || this.#refreshRequested)) this.start();
    });
  }

  private stop(): void {
    this.#generation += 1;
    this.#lifetime?.abort();
    this.#transfer?.abort();
    this.#cursor.requireSnapshot('initial');
    this.#state = freeze({ ...this.#state, connection: 'idle', stale: true });
  }

  private publish(update: Partial<RunStoreState>): void {
    this.#state = freeze({ ...this.#state, ...update });
    const state = this.#state;
    for (const entry of [...this.#listeners]) {
      if (this.#state !== state) break;
      if (!this.#listeners.has(entry)) continue;
      try { entry.listener(state); }
      catch { this.#listeners.delete(entry); }
    }
    if (!this.#listeners.size && !this.#closed) this.stop();
  }

  private async pump(generation: number, signal: AbortSignal): Promise<void> {
    const current = () => !signal.aborted && generation === this.#generation;
    let failures = 0;
    let protocolReview = false;
    while (current()) {
      this.#refreshRequested = false;
      const transfer = new AbortController();
      this.#transfer = transfer;
      const abort = () => transfer.abort();
      signal.addEventListener('abort', abort, { once: true });
      let refreshFromEvent = false;
      let incompatible = false;
      let streaming = false;
      try {
        if (this.#selectionFault) throw new BackendTransportError('BACKEND_INVALID_RESPONSE');
        this.publish({ connection: this.#state.snapshot ? 'refreshing' : 'loading', stale: true });
        if (!current() || transfer.signal.aborted) continue;
        const response = await this.snapshotResponse(transfer.signal);
        if (!current() || transfer.signal.aborted) continue;
        const ticket = this.#cursor.beginSnapshot();
        this.#codec.validateResponse('getRun', response.status, response.body);
        const snapshot = freeze(structuredClone(response.body)) as RunSnapshotView;
        const { selection } = this.#state;
        if (snapshot.run.id !== selection.runId || snapshot.run.session_id !== selection.sessionId
          || snapshot.run.workspace_id !== selection.workspaceId) throw new BackendTransportError('BACKEND_INVALID_RESPONSE');
        const originalAccounting = this.#state.snapshot?.accounting;
        if (originalAccounting && (snapshot.accounting?.limits_ref !== originalAccounting.limits_ref
          || snapshot.accounting.limits.max_loops !== originalAccounting.limits.max_loops)) {
          throw new BackendTransportError('BACKEND_INVALID_RESPONSE');
        }
        if (snapshot.run.last_event_seq < this.#minimumSequence || snapshot.run.version < this.#minimumVersion
          || !this.#cursor.acceptSnapshot(ticket, snapshot.run)) throw new BackendTransportError('BACKEND_INVALID_RESPONSE');
        this.#alternative = undefined;
        if (this.#state.snapshot && snapshot.run.last_event_seq > this.#state.snapshot.run.last_event_seq) failures = 0;
        this.publish({ snapshot, connection: protocolReview ? 'blocked' : 'connecting',
          stale: protocolReview, error: protocolReview ? 'BACKEND_INVALID_RESPONSE' : null });
        if (!current() || transfer.signal.aborted) continue;
        if (protocolReview) return;
        // A terminal snapshot is authoritative; EOF alone never reaches this branch.
        if (terminal.has(snapshot.run.status)) { this.publish({ connection: 'idle' }); return; }
        streaming = true;
        await this.#transport.streamEvents({ operation: 'streamRunEvents', id: selection.runId,
          afterSequence: this.#cursor.lastEventSequence }, (frame, body) => {
          if (!current() || transfer.signal.aborted) return;
          try { this.#codec.validateEvent(frame, body); }
          catch {
            protocolReview = true; refreshFromEvent = true; transfer.abort();
            this.publish({ connection: 'refreshing', stale: true, error: 'BACKEND_INVALID_RESPONSE' });
            return;
          }
          const event = body as RunEvent;
          if (event.schema_version === 3 && event.type === 'accounting.updated') {
            const next = (body as AccountingEvent).payload, original = this.#state.snapshot?.accounting;
            if (!original || next.run_id !== original.run_id || next.limits_ref !== original.limits_ref
              || next.limits.max_loops !== original.limits.max_loops) {
              protocolReview = true; refreshFromEvent = true; transfer.abort();
              this.publish({ connection: 'refreshing', stale: true, error: 'BACKEND_INVALID_RESPONSE' });
              return;
            }
          }
          const result = this.#cursor.reduce(frame, event, this.#state.snapshot!, (state, next) => this.reduceText(state, next));
          if (result.kind === 'duplicate') return;
          if (result.kind === 'applied') {
            failures = 0;
            this.publish({ snapshot: result.value });
          } else {
            if (result.reason === 'invalid_event' || result.reason === 'unsupported_event') protocolReview = true;
            if (event.run_id === selection.runId) {
              this.#minimumSequence = Math.max(this.#minimumSequence, event.seq);
              this.#minimumVersion = Math.max(this.#minimumVersion, event.run_version);
            }
            refreshFromEvent = true;
            transfer.abort();
            this.publish({ connection: 'refreshing', stale: true });
          }
        }, { signal: transfer.signal, onOpen: () => {
          if (current() && !transfer.signal.aborted) this.publish({ connection: 'streaming' });
        } });
      } catch (error) {
        if (!current()) return;
        if (error instanceof BackendHttpError && error.status === 410) this.#cursor.handleHttpStatus(410);
        if (!transfer.signal.aborted) {
          const code = fault(error);
          this.publish({ error: code, stale: true });
          // Invalid protocol and authorization require capability/authentication review by the owner.
          if (code === 'BACKEND_INVALID_RESPONSE' && streaming) {
            protocolReview = true;
            refreshFromEvent = true;
          } else if (this.#selectionFault || code === 'BACKEND_INVALID_RESPONSE' || code === 'BACKEND_DISCONNECTED'
            || (error instanceof BackendHttpError && [400, 401, 403, 404, 422].includes(error.status))) incompatible = true;
        }
      } finally { signal.removeEventListener('abort', abort); }
      if (!current()) return;
      if (this.#refreshRequested) continue;
      if (incompatible) {
        this.publish({ connection: 'blocked', stale: true, error: this.#state.error ?? 'BACKEND_INVALID_RESPONSE' });
        return;
      }
      if (refreshFromEvent) {
        await this.wait(this.#options.refreshDelayMs, signal);
        continue;
      }
      failures += 1;
      if (failures >= this.#options.maxFailures) {
        this.publish({ connection: 'blocked', stale: true, error: this.#state.error ?? 'BACKEND_STREAM_ENDED' });
        return;
      }
      this.publish({ connection: 'reconnecting', stale: true, error: this.#state.error ?? 'BACKEND_STREAM_ENDED' });
      await this.wait(Math.min(this.#options.maxRetryDelayMs, this.#options.retryDelayMs * 2 ** (failures - 1)), signal);
    }
  }

  private async snapshotResponse(signal: AbortSignal) {
    const request = { operation: 'getRun' as const, id: this.#state.selection.runId };
    try { return await this.#transport.request(request, { signal }); }
    catch (error) {
      if (signal.aborted || this.#state.snapshot || !this.#alternative || !(error instanceof BackendHttpError) || error.status !== 409) throw error;
      this.#codec.validateResponse('getRun', error.status, error.body);
      if ((error.body as { error: { code: string } }).error.code !== 'RUN_OBSERVATION_PROTOCOL_MISMATCH') throw error;
      // The authenticated server proves an immutable mode mismatch. Consult the other declared domain once.
      const alternative = this.#alternative;
      this.#alternative = undefined;
      try {
        const response = await alternative.request(request, { signal });
        if (signal.aborted) throw new BackendTransportError('BACKEND_CANCELLED');
        const codec = alternative.observationProtocol && alternative.observationProtocol !== 'frozen-v2'
          ? new LogicalObservationCodec(alternative.observationProtocol) : new FrozenV2BackendContractCodec();
        codec.validateResponse('getRun', response.status, response.body);
        const snapshot = response.body as RunSnapshotView, selection = this.#state.selection;
        if (snapshot.run.id !== selection.runId || snapshot.run.session_id !== selection.sessionId
          || snapshot.run.workspace_id !== selection.workspaceId) throw new BackendTransportError('BACKEND_INVALID_RESPONSE');
        this.#transport = alternative;
        this.#codec = codec;
        this.#cursor = new RunEventCursor(selection.runId, alternative.observationProtocol);
        return response;
      } catch (failure) { this.#selectionFault = true; throw failure; }
    }
  }

  private async wait(milliseconds: number, signal: AbortSignal): Promise<void> {
    const wake = new AbortController();
    this.#transfer = wake;
    const abort = () => wake.abort();
    signal.addEventListener('abort', abort, { once: true });
    if (signal.aborted || this.#refreshRequested) wake.abort();
    try { await delay(milliseconds, wake.signal); }
    finally { signal.removeEventListener('abort', abort); }
  }

  private reduceText(snapshot: RunSnapshotView, event: RunEvent): RunSnapshotView {
    if (event.schema_version === 3 && event.type === 'accounting.updated' && snapshot.accounting
      && event.run_version === snapshot.run.version) {
      const accounting = event.payload as unknown as AccountingEvent['payload'];
      return freeze({ ...snapshot, accounting, run: { ...snapshot.run, last_event_seq: event.seq } });
    }
    // Control events omit related snapshot fields (for example approval review), so reload atomically.
    if (event.type !== 'message.delta' || event.run_version !== snapshot.run.version) throw new Error('SNAPSHOT_REQUIRED');
    const index = snapshot.messages.items.findIndex((message) => message.id === event.payload.message_id);
    const message = snapshot.messages.items[index];
    if (!message || message.run_id !== event.run_id || message.content === undefined
      || provenance.some((key) => message[key] !== event.payload[key])) throw new Error('SNAPSHOT_REQUIRED');
    const next = appendMessageText({ ...message, content: message.content }, event.payload, 16384);
    const items = snapshot.messages.items.slice();
    items[index] = next;
    return freeze({ ...snapshot, run: { ...snapshot.run, last_event_seq: event.seq }, messages: { ...snapshot.messages, items } });
  }
}
