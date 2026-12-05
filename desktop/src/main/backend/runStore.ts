import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { BackendHttpError, BackendTransportError, type BackendHttpTransport } from './httpTransport.js';
import { appendMessageText, RunEventCursor, type EventIdentity, type MessageTextDelta } from './runProjection.js';

// These are read projections of fully validated DTOs; unlisted wire fields are retained.
export interface RunSnapshotView {
  readonly [key: string]: unknown;
  readonly run: {
    readonly [key: string]: unknown;
    readonly id: string;
    readonly session_id: string;
    readonly workspace_id: string;
    readonly version: number;
    readonly last_event_seq: number;
    readonly status: string;
  };
  readonly messages: {
    readonly [key: string]: unknown;
    readonly items: readonly MessageView[];
  };
}

interface MessageView {
  readonly [key: string]: unknown;
  readonly id: string;
  readonly run_id: string | null;
  readonly version: number;
  readonly content?: string;
  readonly content_offset: number;
  readonly status: 'draft' | 'final' | 'partial';
}

interface RunEvent extends EventIdentity {
  readonly payload: MessageTextDelta & Readonly<Record<string, unknown>>;
}

export interface RunSelection {
  readonly runId: string;
  readonly sessionId: string;
  readonly workspaceId: string;
}

export interface RunStoreState {
  readonly selection: RunSelection;
  readonly snapshot: RunSnapshotView | null;
  readonly connection: 'idle' | 'loading' | 'connecting' | 'streaming' | 'refreshing' | 'reconnecting' | 'blocked' | 'closed';
  readonly stale: boolean;
  readonly error: string | null;
}

interface StoreOptions {
  readonly retryDelayMs?: number;
  readonly maxRetryDelayMs?: number;
  readonly maxFailures?: number;
  readonly refreshDelayMs?: number;
}

type Transport = Pick<BackendHttpTransport, 'request' | 'streamEvents'>;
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
  readonly #transport: Transport;
  readonly #codec = new FrozenV2BackendContractCodec();
  readonly #cursor: RunEventCursor;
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

  constructor(selection: RunSelection, transport: Transport, options: StoreOptions = {}) {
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
    this.#cursor = new RunEventCursor(selection.runId);
    this.#state = freeze({ selection: { ...selection }, snapshot: null, connection: 'idle', stale: true, error: null });
  }

  get state(): RunStoreState { return this.#state; }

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
        this.publish({ connection: this.#state.snapshot ? 'refreshing' : 'loading', stale: true });
        if (!current() || transfer.signal.aborted) continue;
        const ticket = this.#cursor.beginSnapshot();
        const response = await this.#transport.request({ operation: 'getRun', id: this.#state.selection.runId }, { signal: transfer.signal });
        if (!current() || transfer.signal.aborted) continue;
        this.#codec.validateResponse('getRun', response.status, response.body);
        const snapshot = freeze(structuredClone(response.body)) as RunSnapshotView;
        const { selection } = this.#state;
        if (snapshot.run.id !== selection.runId || snapshot.run.session_id !== selection.sessionId
          || snapshot.run.workspace_id !== selection.workspaceId) throw new BackendTransportError('BACKEND_INVALID_RESPONSE');
        if (snapshot.run.last_event_seq < this.#minimumSequence || snapshot.run.version < this.#minimumVersion
          || !this.#cursor.acceptSnapshot(ticket, snapshot.run)) throw new BackendTransportError('BACKEND_INVALID_RESPONSE');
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
          catch { protocolReview = true; refreshFromEvent = true; transfer.abort(); return; }
          const event = body as RunEvent;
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
          } else if (code === 'BACKEND_INVALID_RESPONSE' || code === 'BACKEND_DISCONNECTED'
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
