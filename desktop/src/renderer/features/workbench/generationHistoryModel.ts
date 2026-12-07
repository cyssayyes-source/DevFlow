import type { GenerationAttemptView, NativeGenerationBridge } from '../../../shared/nativeGeneration.js';

type Bridge = Pick<NativeGenerationBridge, 'getGenerationState' | 'resolveGenerationRun'>;
export interface GenerationHistoryState {
  readonly entries: readonly GenerationAttemptView[];
  readonly available: boolean;
  readonly loading: boolean;
  readonly resolving: string | null;
  readonly error: string | null;
}
const identifier = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;
const same = (a: unknown, b: unknown): boolean => {
  if (a === b) return true;
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return false;
  const left = Object.keys(a).sort(), right = Object.keys(b).sort();
  return left.length === right.length && left.every((key, index) => key === right[index]
    && same((a as Record<string, unknown>)[key], (b as Record<string, unknown>)[key]));
};
function valid(value: GenerationAttemptView): boolean {
  if (!value || !['requestId', 'handle', 'workspaceId', 'sessionId'].every((key) => {
    const item = value[key as keyof GenerationAttemptView]; return typeof item === 'string' && identifier.test(item);
  }) || !['prepared', 'cancelled', 'not_sent', 'unknown', 'observed'].includes(value.outcome)) return false;
  const status = value.status;
  return status === null || Boolean(status && typeof status === 'object' && status.intent && typeof status.intent === 'object'
    && typeof status.instance_id === 'string' && Number.isSafeInteger(status.observation_id) && status.observation_id >= 0
    && (status.run === null || (status.run && typeof status.run.id === 'string' && identifier.test(status.run.id)
      && typeof status.run.provider_id === 'string' && typeof status.run.model_id === 'string'
      && typeof status.run.created_at === 'string' && Number.isFinite(Date.parse(status.run.created_at))
      && status.run.workspace_id === value.workspaceId && status.run.session_id === value.sessionId)));
}
function accepts(old: GenerationAttemptView, next: GenerationAttemptView): boolean {
  if (old.handle !== next.handle || old.requestId !== next.requestId || old.workspaceId !== next.workspaceId || old.sessionId !== next.sessionId) return false;
  if (!old.status) return true;
  if (!next.status || !same(old.status.intent, next.status.intent)) return false;
  if (old.status.confirmation_id && old.status.confirmation_id !== next.status.confirmation_id) return false;
  if (old.status.run && !same(old.status.run, next.status.run)) return false;
  if (old.status.instance_id === next.status.instance_id) {
    if (old.status.observation_id > next.status.observation_id) return false;
    if (old.status.observation_id === next.status.observation_id && !same(old.status, next.status)) return false;
  }
  return true;
}

/** Receipts are historical. This model can only read retained facts and resolve an original handle. */
export class GenerationHistoryModel {
  readonly #bridge: Bridge;
  readonly #listeners = new Set<() => void>();
  #state: GenerationHistoryState = Object.freeze({ entries: [], available: false, loading: false, resolving: null, error: null });
  #revision = 0;
  #pending = false;
  #reload = false;
  constructor(bridge: Bridge) { this.#bridge = bridge; }
  snapshot = (): GenerationHistoryState => this.#state;
  subscribe = (listener: () => void): (() => void) => { this.#listeners.add(listener); return () => { this.#listeners.delete(listener); }; };
  available(value: boolean): void {
    if (value === this.#state.available) return;
    this.#revision++;
    this.publish({ ...this.#state, available: value, loading: false, resolving: null });
  }
  cancel(): void { this.#revision++; this.#reload = false; this.publish({ ...this.#state, loading: false, resolving: null }); }
  remember(value: GenerationAttemptView): boolean {
    const entries = this.#state.entries, old = entries.find((entry) => entry.handle === value?.handle);
    if (!valid(value) || (old && !accepts(old, value))
      || entries.some((entry) => entry.requestId === value.requestId && entry.handle !== value.handle)
      || (!old && entries.length >= 256)) {
      this.publish({ ...this.#state, error: 'GENERATION_HISTORY_MISMATCH' }); return false;
    }
    this.publish({ ...this.#state, entries: old ? entries.map((entry) => entry.handle === value.handle ? value : entry) : [...entries, value], error: null });
    return true;
  }
  async load(): Promise<void> {
    if (!this.#state.available) return;
    if (this.#pending) { this.#reload = true; return; }
    await this.operation(null, async () => {
      const reply = await this.#bridge.getGenerationState();
      if (!reply.ok) return { error: reply.code };
      const values = reply.value.attempts;
      if (!Array.isArray(values) || values.length > 256 || values.some((value) => !valid(value))
        || new Set(values.map((value) => value.handle)).size !== values.length
        || new Set(values.map((value) => value.requestId)).size !== values.length) return { error: 'GENERATION_HISTORY_MISMATCH' };
      const entries = new Map(this.#state.entries.map((entry) => [entry.handle, entry]));
      for (const value of values) {
        const old = entries.get(value.handle);
        if (old && !accepts(old, value)) return { error: 'GENERATION_HISTORY_MISMATCH' };
        if ([...entries.values()].some((entry) => entry.requestId === value.requestId && entry.handle !== value.handle)) return { error: 'GENERATION_HISTORY_MISMATCH' };
        entries.set(value.handle, value);
      }
      if (entries.size > 256) return { error: 'GENERATION_CAPACITY' };
      return { entries: [...entries.values()], error: null };
    });
  }
  async resolve(handle: string): Promise<void> {
    if (!this.#state.available || this.#pending) return;
    const original = this.#state.entries.find((entry) => entry.handle === handle);
    if (!original?.status) return;
    await this.operation(handle, async () => {
      const reply = await this.#bridge.resolveGenerationRun(original.handle);
      if (!reply.ok) return { error: reply.code };
      if (!valid(reply.value) || !accepts(original, reply.value) || reply.value.outcome !== 'observed') return { error: 'GENERATION_HISTORY_MISMATCH' };
      return { entries: this.#state.entries.map((entry) => entry.handle === handle ? reply.value : entry), error: null };
    });
  }
  private async operation(handle: string | null, work: () => Promise<Partial<GenerationHistoryState>>): Promise<void> {
    const revision = this.#revision;
    this.#pending = true;
    this.publish({ ...this.#state, loading: handle === null, resolving: handle, error: null });
    try {
      const result = await work();
      if (revision === this.#revision) this.publish({ ...this.#state, ...result });
    } catch {
      if (revision === this.#revision) this.publish({ ...this.#state, error: 'GENERATION_CHANNEL_UNAVAILABLE' });
    } finally {
      this.#pending = false;
      if (revision === this.#revision) this.publish({ ...this.#state, loading: false, resolving: null });
      if (this.#reload) { this.#reload = false; if (this.#state.available) void this.load(); }
    }
  }
  private publish(value: GenerationHistoryState): void {
    this.#state = Object.freeze({ ...value, entries: Object.freeze(value.entries.map((entry) => Object.freeze(structuredClone(entry)))) });
    for (const listener of this.#listeners) listener();
  }
}
