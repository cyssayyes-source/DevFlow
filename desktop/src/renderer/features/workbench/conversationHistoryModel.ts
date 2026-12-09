import type { MessageView, RunSelection, RunSnapshotView, RunStoreState } from '../../../shared/runProjection.js';
import type { WorkbenchReadResult } from '../../../shared/workbench.js';

export interface ConversationHistoryBridge {
  listSessionMessages(request: { sessionId: string; cursor?: string; limit?: number }): Promise<WorkbenchReadResult<MessageView>>;
  getSessionRunSnapshot(request: RunSelection): Promise<{ readonly ok: true; readonly snapshot: RunSnapshotView } | { readonly ok: false; readonly code: string }>;
}
interface HistoryState {
  readonly messages: readonly MessageView[]; readonly runs: ReadonlyMap<string, RunStoreState>;
  readonly loading: boolean; readonly next: boolean; readonly error: string | null;
}

/** Session pages and terminal snapshots are independent of the one live control observation. */
export class ConversationHistoryModel {
  readonly #bridge: ConversationHistoryBridge;
  readonly #sessionId: string;
  readonly #workspaceId: string;
  readonly #listeners = new Set<() => void>();
  #state: HistoryState = { messages: [], runs: new Map(), loading: false, next: false, error: null };
  #cursor: string | null = null;
  #cursors = new Set<string>();
  #generation = 0;
  constructor(bridge: ConversationHistoryBridge, sessionId: string, workspaceId: string) {
    this.#bridge = bridge; this.#sessionId = sessionId; this.#workspaceId = workspaceId;
  }
  subscribe = (listener: () => void): (() => void) => { this.#listeners.add(listener); return () => { this.#listeners.delete(listener); }; };
  snapshot = (): HistoryState => this.#state;
  remember(state: RunStoreState): void {
    if (state.selection.sessionId !== this.#sessionId || state.selection.workspaceId !== this.#workspaceId || !state.snapshot) return;
    const run = state.snapshot.run;
    if (run.id !== state.selection.runId || run.session_id !== this.#sessionId || run.workspace_id !== this.#workspaceId) return;
    const previous = this.#state.runs.get(run.id);
    if (previous?.snapshot && (previous.snapshot.run.version > run.version
      || previous.snapshot.run.version === run.version && previous.snapshot.run.last_event_seq > run.last_event_seq)) return;
    const runs = new Map(this.#state.runs); runs.set(run.id, state);
    this.update({ ...this.#state, runs });
  }
  cancel(): void { this.#generation++; this.update({ ...this.#state, loading: false }); }
  async load(direction: 'first' | 'next' = 'first'): Promise<void> {
    if (this.#state.loading || (direction === 'next' && !this.#state.next)) return;
    const generation = ++this.#generation;
    const cursor = direction === 'next' ? this.#cursor : null;
    this.update({ ...this.#state, loading: true, error: null });
    try {
      const reply = await this.#bridge.listSessionMessages({ sessionId: this.#sessionId, limit: 50, ...(cursor ? { cursor } : {}) });
      if (generation !== this.#generation) return;
      if (!reply.ok) throw new Error(reply.code);
      if (reply.page.items.length > 100 || new Set(reply.page.items.map((item) => item.id)).size !== reply.page.items.length
        || (reply.page.next_cursor !== null && (reply.page.next_cursor === cursor || (direction === 'next' && this.#cursors.has(reply.page.next_cursor))))) throw new Error('WORKBENCH_READ_FAILED');
      const existing = direction === 'next' ? this.#state.messages : [];
      if (direction === 'next' && reply.page.items.some((item) => existing.some((original) => original.id === item.id))) throw new Error('WORKBENCH_READ_FAILED');
      if (existing.length + reply.page.items.length > 1000) throw new Error('CONVERSATION_HISTORY_LIMIT');
      if (direction === 'first') this.#cursors.clear();
      if (cursor) this.#cursors.add(cursor);
      this.#cursor = reply.page.next_cursor;
      const messages = [...existing, ...reply.page.items];
      this.update({ ...this.#state, messages, next: this.#cursor !== null });
      for (const runId of new Set(messages.flatMap((message) => message.run_id ? [message.run_id] : []))) {
        if (generation !== this.#generation) return;
        const cached = this.#state.runs.get(runId);
        if (cached?.snapshot && (!cached.stale || ['succeeded', 'failed', 'cancelled'].includes(cached.snapshot.run.status))) continue;
        const selection = { runId, sessionId: this.#sessionId, workspaceId: this.#workspaceId };
        const result = await this.#bridge.getSessionRunSnapshot(selection);
        if (generation !== this.#generation) return;
        if (!result.ok) { this.update({ ...this.#state, error: result.code }); continue; }
        const run = result.snapshot.run;
        if (run.id !== runId || run.session_id !== this.#sessionId || run.workspace_id !== this.#workspaceId) throw new Error('CONVERSATION_RUN_MISMATCH');
        const runs = new Map(this.#state.runs);
        const original = runs.get(runId)?.snapshot?.run;
        if (original && (original.version > run.version
          || original.version === run.version && original.last_event_seq >= run.last_event_seq)) continue;
        runs.set(runId, { selection, snapshot: result.snapshot, connection: 'idle',
          stale: !['succeeded', 'failed', 'cancelled'].includes(run.status), error: null });
        this.update({ ...this.#state, runs: new Map(runs) });
      }
      this.update({ ...this.#state, loading: false });
    } catch (error) {
      if (generation === this.#generation) this.update({ ...this.#state, loading: false, error: error instanceof Error ? error.message : 'WORKBENCH_READ_FAILED' });
    }
  }
  private update(state: HistoryState): void { this.#state = state; for (const listener of this.#listeners) listener(); }
}
