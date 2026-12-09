import type { GenerationAttemptView, GenerationPrepareInput, NativeGenerationBridge } from '../../../shared/nativeGeneration.js';
import type { SessionView } from '../../../shared/workbench.js';
import type { GenerationConfigurationModel } from './generationConfigurationModel.js';
import type { GenerationHistoryModel } from './generationHistoryModel.js';

type Bridge = Pick<NativeGenerationBridge, 'getGenerationState' | 'resolveGenerationRun' | 'invalidateGenerationSelection'
  | 'selectGenerationWorkspace' | 'sendGenerationRun'>;
export interface GenerationSendContext {
  readonly workspaceId: string; readonly sessionId: string; readonly selectionKey: string;
  readonly available: boolean; readonly currentRun: SessionView['current_run']; readonly archived: boolean;
}
export interface CreatedSend {
  readonly workspaceId: string; readonly sessionId: string; readonly runId: string; readonly text: string | null;
  readonly sourceMessageIds: readonly string[] | null;
}
export interface LocalSendView {
  readonly workspaceId: string; readonly sessionId: string; readonly text: string;
  readonly startedAt: number; readonly requestId: string | null;
  readonly phase: 'preparing' | 'dispatching' | 'unknown' | 'not_sent' | 'created';
  readonly runId: string | null;
}
interface LocalAttempt {
  readonly requestId: string; readonly workspaceId: string; readonly sessionId: string; readonly text: string;
  request: GenerationPrepareInput | null; dispatched: boolean;
}
const terminal = (status: string): boolean => ['succeeded', 'failed', 'cancelled'].includes(status);
const sessionKey = (context: { readonly workspaceId: string; readonly sessionId: string }): string => JSON.stringify([context.workspaceId, context.sessionId]);
const unresolved = (entry: GenerationAttemptView): boolean => {
  if (entry.outcome === 'not_sent' || entry.outcome === 'cancelled' || entry.status?.run) return false;
  const status = entry.status;
  return !(status && !status.operation_pending && status.worker_state === 'not_received'
    && (status.expired || status.state === 'revoked'));
};

/** Retains one original Send through navigation and lost replies. Only main can prepare/start it. */
export class GenerationSendModel {
  readonly history: GenerationHistoryModel;
  readonly #bridge: Bridge;
  readonly #configuration: GenerationConfigurationModel;
  readonly #newKey: () => string;
  readonly #listeners = new Set<() => void>();
  readonly #attempts = new Map<string, LocalAttempt>();
  readonly #awaitingCurrent = new Map<string, string>();
  readonly #delivered = new Set<string>();
  readonly #localSends = new Map<string, LocalSendView>();
  #context: GenerationSendContext | null = null;
  #revision = 0;
  #version = 0;
  #busy = false;
  #code: string | null = null;
  #barrier: Promise<boolean> = Promise.resolve(true);
  #barrierReady = true;

  constructor(bridge: Bridge, configuration: GenerationConfigurationModel, history: GenerationHistoryModel, newKey: () => string = () => crypto.randomUUID()) {
    this.#bridge = bridge; this.#configuration = configuration; this.#newKey = newKey;
    this.history = history;
    this.history.subscribe(() => this.publish());
    this.#configuration.subscribe(() => this.publish());
  }
  subscribe = (listener: () => void): (() => void) => { this.#listeners.add(listener); return () => { this.#listeners.delete(listener); }; };
  revision = (): number => this.#version;
  get busy(): boolean { return this.#busy; }
  get code(): string | null { return this.#code; }
  localSend(workspaceId: string, sessionId: string): LocalSendView | null {
    const value = this.#localSends.get(sessionKey({ workspaceId, sessionId }));
    if (!value) return null;
    const entry = this.history.snapshot().entries.find((item) => item.requestId === value.requestId);
    return entry?.status?.run ? { ...value, phase: 'created', runId: entry.status.run.id } : value;
  }
  select(context: GenerationSendContext | null): void {
    const old = this.#context;
    const changed = old?.workspaceId !== context?.workspaceId || old?.sessionId !== context?.sessionId
      || old?.selectionKey !== context?.selectionKey || old?.available !== context?.available
      || old?.archived !== context?.archived || old?.currentRun?.id !== context?.currentRun?.id;
    this.#context = context ? structuredClone(context) : null;
    if (context && context.currentRun?.id === this.#awaitingCurrent.get(sessionKey(context))) this.#awaitingCurrent.delete(sessionKey(context));
    if (!changed) { this.publish(); return; }
    const revision = ++this.#revision;
    this.#code = null; this.#barrierReady = false;
    if (!old?.available && !context?.available) {
      this.#barrierReady = true; this.#barrier = Promise.resolve(true); this.publish(); return;
    }
    // Dispatch invalidation immediately, even while Send waits in main. The next selection awaits its acknowledgement.
    this.#barrier = this.#bridge.invalidateGenerationSelection().then((reply) => reply.ok && reply.value === null, () => false);
    void this.#barrier.then((ok) => {
      if (revision !== this.#revision) return;
      this.#barrierReady = ok;
      if (!ok) this.#code = 'GENERATION_SELECTION_CHANGED';
      else if (this.#context?.available) void this.history.load();
      this.publish();
    });
    this.publish();
  }
  pending(workspaceId: string, sessionId: string): GenerationAttemptView | null {
    return this.history.snapshot().entries.find((entry) => entry.workspaceId === workspaceId && entry.sessionId === sessionId && unresolved(entry)) ?? null;
  }
  block(maxLoops: number | null): string | null {
    const context = this.#context;
    if (!context?.available || context.archived || !this.history.snapshot().available) return 'GENERATION_UNAVAILABLE';
    if (this.#busy || !this.#barrierReady || this.history.snapshot().loading || this.history.snapshot().resolving) return 'GENERATION_BUSY';
    if (this.history.snapshot().error) return this.history.snapshot().error;
    if (this.#configuration.snapshot().busy) return 'GENERATION_BUSY';
    if (this.#configuration.snapshot().phase === 'unavailable') return 'GENERATION_CONFIG_UNTRUSTED';
    if (!Number.isSafeInteger(maxLoops) || maxLoops! < 1) return 'GENERATION_LOOPS_REQUIRED';
    if (context.currentRun && !terminal(context.currentRun.status)) return 'GENERATION_RUN_ACTIVE';
    if (this.#awaitingCurrent.has(sessionKey(context))) return 'GENERATION_RUN_REFRESH_REQUIRED';
    const entries = this.history.snapshot().entries;
    if (this.pending(context.workspaceId, context.sessionId) || [...this.#attempts.values()].some((entry) =>
      sessionKey(entry) === sessionKey(context) && entry.dispatched && !entries.some((value) => value.requestId === entry.requestId))) return 'GENERATION_RESOLVE_REQUIRED';
    return null;
  }
  async send(text: string, maxLoops: number | null, sourceMessageIds: readonly string[] = []): Promise<CreatedSend | null> {
    if (this.block(maxLoops) || !text.trim() || text.length > 20_000) return null;
    if (!Array.isArray(sourceMessageIds) || sourceMessageIds.length > 100 || new Set(sourceMessageIds).size !== sourceMessageIds.length
      || sourceMessageIds.some((id) => typeof id !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(id))) {
      this.#code = 'GENERATION_SOURCES_INVALID'; this.publish(); return null;
    }
    const sources = Object.freeze([...sourceMessageIds]);
    const context = structuredClone(this.#context!), revision = this.#revision;
    const local: LocalSendView = { workspaceId: context.workspaceId, sessionId: context.sessionId, text,
      startedAt: Date.now(), requestId: null, phase: 'preparing', runId: null };
    this.#localSends.set(sessionKey(context), local);
    this.#busy = true; this.#code = null; this.publish();
    let attempt: LocalAttempt | undefined;
    try {
      if (!await this.#barrier || !this.current(revision)) return null;
      await this.history.load();
      if (!this.current(revision) || this.history.snapshot().error || this.pending(context.workspaceId, context.sessionId)) return null;
      await this.#configuration.synchronize();
      if (!this.current(revision)) return null;
      const configuration = this.#configuration.snapshot();
      if (configuration.busy || configuration.phase !== 'ready' || !configuration.profile) {
        this.#code = configuration.code ?? 'GENERATION_CONFIG_UNTRUSTED'; return null;
      }
      const selection = await this.#bridge.selectGenerationWorkspace({ workspaceId: context.workspaceId, sessionId: context.sessionId });
      if (!this.current(revision)) return null;
      if (!selection.ok) { this.#code = selection.code; return null; }
      if (this.#attempts.size >= 256) { this.#code = 'GENERATION_CAPACITY'; return null; }
      attempt = { requestId: this.#newKey(), workspaceId: context.workspaceId, sessionId: context.sessionId, text, request: null, dispatched: false };
      attempt.request = Object.freeze({ requestId: attempt.requestId, selectionId: selection.value.selectionId,
        configId: configuration.profile.record.proposal.config_id, text, maxLoops: maxLoops!, sourceMessageIds: sources });
      if (new TextEncoder().encode(JSON.stringify(attempt.request)).byteLength > 16_384) { this.#code = 'GENERATION_REQUEST_TOO_LARGE'; return null; }
      attempt.dispatched = true;
      this.#attempts.set(attempt.requestId, attempt);
      this.#localSends.set(sessionKey(context), { ...local, requestId: attempt.requestId, phase: 'dispatching' });
      this.publish();
      const reply = await this.#bridge.sendGenerationRun(attempt.request);
      if (reply.ok) {
        if (reply.value.requestId !== attempt.requestId || sessionKey(reply.value) !== sessionKey(context) || !this.history.remember(reply.value)) {
          this.#code = 'GENERATION_HISTORY_MISMATCH'; return null;
        }
      } else {
        this.#code = reply.code; await this.history.load();
        if (['GENERATION_BUSY', 'GENERATION_INVALID_REQUEST', 'GENERATION_CONFIG_UNTRUSTED', 'GENERATION_SELECTION_CHANGED', 'GENERATION_INVALID_DOCUMENT'].includes(reply.code)
          && !this.history.snapshot().error && !this.history.snapshot().entries.some((value) => value.requestId === attempt!.requestId)) attempt.dispatched = false;
      }
      const entry = this.history.snapshot().entries.find((value) => value.requestId === attempt!.requestId);
      if (entry?.status?.run) this.awaitCurrent(context, entry.status.run.id);
      return this.current(revision) ? this.created(attempt, entry) : null;
    } catch {
      this.#code = 'GENERATION_CHANNEL_UNAVAILABLE';
      if (attempt?.dispatched) await this.history.load();
      return null;
    } finally {
      const entry = this.history.snapshot().entries.find((value) => value.requestId === attempt?.requestId);
      this.#localSends.set(sessionKey(context), { ...local, requestId: attempt?.requestId ?? null,
        runId: entry?.status?.run?.id ?? null,
        phase: entry?.status?.run ? 'created' : attempt?.dispatched && (!entry || unresolved(entry)) ? 'unknown' : 'not_sent' });
      this.#busy = false; this.publish();
    }
  }
  async resolve(): Promise<CreatedSend | null> {
    const context = this.#context;
    if (!context?.available || this.#busy) return null;
    const revision = this.#revision;
    const target = this.pending(context.workspaceId, context.sessionId)?.requestId
      ?? [...this.#attempts.values()].reverse().find((entry) => sessionKey(entry) === sessionKey(context) && entry.dispatched && !this.#delivered.has(entry.requestId))?.requestId;
    this.#busy = true; this.#code = null; this.publish();
    try {
      await this.history.load();
      if (!this.current(revision)) return null;
      const entry = this.history.snapshot().entries.find((value) => value.requestId === target);
      if (entry?.status && !entry.status.run) await this.history.resolve(entry.handle);
      if (!this.current(revision)) return null;
      for (const attempt of [...this.#attempts.values()].reverse()) {
        if (sessionKey(attempt) !== sessionKey(context) || attempt.requestId !== target) continue;
        const result = this.created(attempt, this.history.snapshot().entries.find((value) => value.requestId === attempt.requestId));
        if (result) { this.awaitCurrent(context, result.runId); return result; }
      }
      const restored = this.history.snapshot().entries.find((value) => value.requestId === target);
      if (restored?.status?.run && !this.#delivered.has(restored.requestId)) {
        this.#delivered.add(restored.requestId); this.awaitCurrent(context, restored.status.run.id);
        return { workspaceId: restored.workspaceId, sessionId: restored.sessionId, runId: restored.status.run.id, text: null, sourceMessageIds: null };
      }
      return null;
    } finally { this.#busy = false; this.publish(); }
  }
  private current(revision: number): boolean { return revision === this.#revision && Boolean(this.#context?.available); }
  private created(attempt: LocalAttempt, entry?: GenerationAttemptView): CreatedSend | null {
    if (this.#delivered.has(attempt.requestId) || !entry?.status?.run || entry.requestId !== attempt.requestId || sessionKey(entry) !== sessionKey(attempt)) return null;
    this.#delivered.add(attempt.requestId);
    return { workspaceId: attempt.workspaceId, sessionId: attempt.sessionId, runId: entry.status.run.id, text: attempt.text,
      sourceMessageIds: attempt.request?.sourceMessageIds ?? null };
  }
  private awaitCurrent(context: GenerationSendContext, runId: string): void {
    if (this.#context?.currentRun?.id !== runId) this.#awaitingCurrent.set(sessionKey(context), runId);
  }
  private publish(): void { this.#version++; for (const listener of this.#listeners) listener(); }
}
