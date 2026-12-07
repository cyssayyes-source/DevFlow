import { RunStore, type RunSelection, type RunStoreState, type RunObservationTransport } from './runStore.js';
import type { BackendHttpTransport } from './httpTransport.js';
import { canRetryRunObservation, type ObservationResult, type ObservationRetryResult, type RunObservationUpdate } from '../../shared/runObservation.js';

interface Observer {
  readonly send: (update: RunObservationUpdate) => void;
  latest?: RunStoreState;
  pending: number | null;
  timeout?: ReturnType<typeof setTimeout>;
  unsubscribe?: () => void;
}

const invalid: ObservationResult = Object.freeze({ ok: false, code: 'INVALID_OBSERVATION' });
const identifier = (value: unknown): value is string => typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(value);
function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    && Object.getPrototypeOf(value) === Object.prototype;
}

/** Main-process owner for one renderer's observations, installed after K7 binding verification. */
export class RunObservationBroker {
  readonly #observers = new Map<string, Observer>();
  readonly #closing = new Set<Promise<void>>();
  readonly #ackTimeoutMs: number;
  #transport: BackendHttpTransport | undefined;
  #alternative: BackendHttpTransport | undefined;
  #store: RunStore | undefined;
  #delivery = 0;
  #closed = false;

  constructor(options: { ackTimeoutMs?: number } = {}) {
    this.#ackTimeoutMs = options.ackTimeoutMs ?? 15_000;
    if (!Number.isSafeInteger(this.#ackTimeoutMs) || this.#ackTimeoutMs < 1 || this.#ackTimeoutMs > 60_000) {
      throw new RangeError('Invalid observation deadline');
    }
  }

  /** Not an IPC method. Binding may only be supplied by the verified lifecycle owner. */
  bind(transport: BackendHttpTransport, alternative?: BackendHttpTransport): void {
    if (this.#closed || this.#transport) throw new Error('OBSERVATION_BINDING_EXISTS');
    if (alternative && alternative.observationProtocol === transport.observationProtocol) throw new Error('OBSERVATION_PROTOCOL_DUPLICATED');
    this.#transport = transport;
    this.#alternative = alternative;
  }

  get state(): RunStoreState | undefined { return this.#store?.state; }
  get transport(): RunObservationTransport | undefined { return this.#store?.transport; }

  refresh(): void { this.#store?.refresh(); }

  retry(selection: unknown): ObservationRetryResult {
    if (!record(selection) || Object.keys(selection).length !== 3
      || !['runId', 'sessionId', 'workspaceId'].every((key) => identifier(selection[key]))) return invalid;
    if (this.#closed || !this.#transport || !this.#store || !this.#observers.size) return { ok: false, code: 'BACKEND_UNAVAILABLE' };
    const original = this.#store.state.selection;
    if (selection.runId !== original.runId || selection.sessionId !== original.sessionId || selection.workspaceId !== original.workspaceId)
      return { ok: false, code: 'RUN_SELECTION_CONFLICT' };
    if (!canRetryRunObservation(this.#store.state)) return { ok: false, code: 'OBSERVATION_RETRY_UNAVAILABLE' };
    this.#store.retry();
    return { ok: true };
  }

  observe(request: unknown, send: (update: RunObservationUpdate) => void): ObservationResult {
    if (!record(request) || Object.keys(request).length !== 2 || !identifier(request.subscriptionId)
      || !record(request.selection) || Object.keys(request.selection).length !== 3
      || !['runId', 'sessionId', 'workspaceId'].every((key) => identifier(request.selection && (request.selection as Record<string, unknown>)[key]))) return invalid;
    if (typeof send !== 'function') return invalid;
    if (!this.#transport || this.#closed) return { ok: false, code: 'BACKEND_UNAVAILABLE' };
    if (this.#observers.has(request.subscriptionId)) return invalid;
    if (this.#observers.size >= 8) return { ok: false, code: 'OBSERVATION_LIMIT' };
    const selection = request.selection as unknown as RunSelection;
    const existing = this.#store?.state.selection;
    if (existing && (existing.runId !== selection.runId || existing.sessionId !== selection.sessionId
      || existing.workspaceId !== selection.workspaceId)) return { ok: false, code: 'RUN_SELECTION_CONFLICT' };
    this.#store ??= new RunStore(selection, this.#transport, {}, this.#alternative);
    const id = request.subscriptionId;
    const observer: Observer = { send, pending: null };
    this.#observers.set(id, observer);
    const unsubscribe = this.#store.subscribe((state) => {
      if (this.#observers.get(id) !== observer) return;
      observer.latest = state;
      this.deliver(id, observer);
    });
    if (this.#observers.get(id) === observer) observer.unsubscribe = unsubscribe;
    else unsubscribe();
    return { ok: true };
  }

  acknowledge(request: unknown): void {
    if (!record(request) || Object.keys(request).length !== 2 || !identifier(request.subscriptionId)
      || typeof request.delivery !== 'number' || !Number.isSafeInteger(request.delivery)) return;
    const observer = this.#observers.get(request.subscriptionId);
    if (!observer || observer.pending !== request.delivery) return;
    clearTimeout(observer.timeout);
    observer.timeout = undefined;
    observer.pending = null;
    this.deliver(request.subscriptionId, observer);
  }

  unobserve(id: unknown): void {
    if (!identifier(id)) return;
    const observer = this.#observers.get(id);
    if (!observer) return;
    this.#observers.delete(id);
    clearTimeout(observer.timeout);
    observer.unsubscribe?.();
    if (!this.#observers.size) this.releaseStore();
  }

  /** Navigation/process loss releases subscriptions; it does not cancel business Runs. */
  resetRenderer(): void {
    for (const id of [...this.#observers.keys()]) this.unobserve(id);
    this.releaseStore();
  }

  async close(): Promise<void> {
    this.#closed = true;
    this.resetRenderer();
    this.#transport = undefined;
    this.#alternative = undefined;
    await Promise.all(this.#closing);
  }

  private deliver(id: string, observer: Observer): void {
    if (observer.pending !== null || !observer.latest) return;
    if (this.#delivery === Number.MAX_SAFE_INTEGER) { this.unobserve(id); return; }
    const state = observer.latest;
    observer.latest = undefined;
    observer.pending = ++this.#delivery;
    observer.timeout = setTimeout(() => {
      try { observer.send({ subscriptionId: id, delivery: ++this.#delivery, kind: 'error', code: 'OBSERVATION_TIMEOUT' }); }
      catch { /* The renderer may already be gone. */ }
      this.unobserve(id);
    }, this.#ackTimeoutMs);
    try { observer.send({ subscriptionId: id, delivery: observer.pending, kind: 'state', state }); }
    catch { this.unobserve(id); }
  }

  private releaseStore(): void {
    const store = this.#store;
    this.#store = undefined;
    if (!store) return;
    const closing = store.close();
    this.#closing.add(closing);
    void closing.then(() => this.#closing.delete(closing), () => this.#closing.delete(closing));
  }
}
