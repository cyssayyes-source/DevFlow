import type { GuidanceBody, PauseBody, RecoveryBody, RunCommand, RunCommandResult, RunControlBridge, VersionBody } from '../../../shared/runControl.js';
import type { RunStoreState } from '../../../shared/runProjection.js';

export type RunAction = 'pause' | 'continue' | 'cancel' | 'retry' | 'recheck' | 'guidance';
type Bridge = Pick<RunControlBridge, 'pauseRun' | 'continueRun' | 'cancelRun' | 'retryRun' | 'recoverRun' | 'submitGuidance'>;
type Attempt = { readonly operation: 'pauseRun' | 'continueRun'; readonly request: RunCommand<PauseBody> }
  | { readonly operation: 'cancelRun' | 'retryRun'; readonly request: RunCommand<VersionBody> }
  | { readonly operation: 'recoverRun'; readonly request: RunCommand<RecoveryBody> }
  | { readonly operation: 'submitGuidance'; readonly request: RunCommand<GuidanceBody> };
interface Entry {
  readonly runId: string; readonly action: RunAction;
  draft: string; sending: boolean; error: string | null; attempt?: Attempt; result?: RunCommandResult;
}
const terminal = new Set(['succeeded', 'failed', 'cancelled']);
const accepting = new Set(['queued', 'running', 'waiting_input', 'waiting_approval', 'recovering', 'recovery_required']);
const key = (runId: string, action: RunAction) => JSON.stringify([runId, action]);

export function runActionBlock(state: RunStoreState | null, action: RunAction, available: boolean): string | null {
  if (!available) return 'BACKEND_UNAVAILABLE';
  const run = state?.snapshot?.run;
  if (!run || run.id !== state.selection.runId) return 'RUN_NOT_SELECTED';
  if (action !== 'cancel' && (state.stale || !['streaming', 'connecting', 'idle'].includes(state.connection))) return 'RUN_SNAPSHOT_STALE';
  if (action === 'cancel') return terminal.has(run.status) ? 'COMMAND_STATE_CHANGED' : null;
  if (action === 'retry') return ['failed', 'cancelled'].includes(run.status) ? null : 'COMMAND_STATE_CHANGED';
  if (action === 'recheck') return ['recovering', 'recovery_required'].includes(run.status) ? null : 'COMMAND_STATE_CHANGED';
  if (!accepting.has(run.status)) return 'COMMAND_STATE_CHANGED';
  if (action === 'pause' && run.pause_status !== 'active') return 'COMMAND_STATE_CHANGED';
  if (action === 'continue' && (run.pause_status === 'active' || ['recovering', 'recovery_required'].includes(run.status))) return 'COMMAND_STATE_CHANGED';
  return null;
}

function receiptRun(result: RunCommandResult | undefined): Record<string, unknown> | undefined {
  if (result?.outcome !== 'accepted' || !result.receipt || typeof result.receipt !== 'object') return undefined;
  const receipt = result.receipt as Record<string, unknown>;
  const run = receipt.run ?? receipt;
  return run && typeof run === 'object' && !Array.isArray(run) ? run as Record<string, unknown> : undefined;
}

/** The workspace owns this model across panel mounts; unknown requests are never replaced or evicted. */
export class RunActionsModel {
  readonly #bridge: Bridge;
  readonly #newKey: () => string;
  readonly #entries = new Map<string, Entry>();
  readonly #listeners = new Set<() => void>();
  #revision = 0;
  constructor(bridge: Bridge, newKey: () => string = () => crypto.randomUUID()) { this.#bridge = bridge; this.#newKey = newKey; }
  subscribe = (listener: () => void): (() => void) => { this.#listeners.add(listener); return () => { this.#listeners.delete(listener); }; };
  revision = (): number => this.#revision;
  view(runId: string, action: RunAction): Readonly<Entry> {
    return this.#entries.get(key(runId, action)) ?? { runId, action, draft: '', sending: false,
      error: this.#entries.size >= 64 ? 'COMMAND_HISTORY_FULL' : null };
  }
  newRunId(runId: string): string | null {
    const run = receiptRun(this.#entries.get(key(runId, 'retry'))?.result);
    return typeof run?.id === 'string' && run.id !== runId && run.retry_of_run_id === runId ? run.id : null;
  }
  editGuidance(runId: string, text: string): void {
    const entry = this.entry(runId, 'guidance');
    if (!entry || entry.sending || ['unknown', 'accepted'].includes(entry.result?.outcome ?? '')) return;
    if (text.length > 32_768) { entry.error = 'GUIDANCE_TOO_LARGE'; this.changed(); return; }
    entry.draft = text; entry.error = null; this.changed();
  }
  reconcile(state: RunStoreState | null): void {
    const run = state?.snapshot?.run;
    if (!run || state.stale || run.id !== state.selection.runId) return;
    let removed = false;
    for (const [id, entry] of this.#entries) {
      if (entry.runId !== run.id || entry.sending || entry.action === 'retry') continue;
      const accepted = receiptRun(entry.result);
      if (accepted?.id === run.id && Number.isSafeInteger(accepted.version) && Number.isSafeInteger(accepted.last_event_seq)
        && run.version >= (accepted.version as number) && run.last_event_seq >= (accepted.last_event_seq as number)) {
        this.#entries.delete(id); removed = true;
      }
    }
    if (removed) this.changed();
  }
  async submit(state: RunStoreState | null, action: RunAction, available: boolean): Promise<void> {
    const run = state?.snapshot?.run;
    if (!run) return;
    const entry = this.entry(run.id, action);
    if (!entry || entry.sending || ['unknown', 'accepted'].includes(entry.result?.outcome ?? '')) return;
    const block = runActionBlock(state, action, available);
    if (block) { entry.result = { outcome: 'not_sent', code: block }; this.changed(); return; }
    if (action === 'guidance') {
      if (!entry.draft.trim()) { entry.error = 'GUIDANCE_EMPTY'; this.changed(); return; }
      if ([...entry.draft].length > 16_384
        || new TextEncoder().encode(JSON.stringify({ kind: 'guidance', text: entry.draft })).length > 65_536) {
        entry.error = 'GUIDANCE_TOO_LARGE'; this.changed(); return;
      }
    }
    const common = { runId: run.id, idempotencyKey: this.#newKey() };
    if (action === 'pause' || action === 'continue') entry.attempt = { operation: action === 'pause' ? 'pauseRun' : 'continueRun',
      request: { ...common, body: { expected_pause_generation: run.pause_generation } } };
    else if (action === 'cancel' || action === 'retry') entry.attempt = { operation: action === 'cancel' ? 'cancelRun' : 'retryRun',
      request: { ...common, body: { expected_run_version: run.version } } };
    else if (action === 'recheck') entry.attempt = { operation: 'recoverRun', request: { ...common,
      body: { action: 'recheck', expected_run_version: run.version } } };
    else entry.attempt = { operation: 'submitGuidance', request: { ...common, body: { kind: 'guidance', text: entry.draft } } };
    Object.freeze(entry.attempt.request.body); Object.freeze(entry.attempt.request); Object.freeze(entry.attempt);
    await this.dispatch(entry);
  }
  async retryUnknown(state: RunStoreState | null, action: RunAction, available: boolean): Promise<void> {
    const entry = state && this.#entries.get(key(state.selection.runId, action));
    if (!entry || entry.sending || entry.result?.outcome !== 'unknown' || !entry.attempt || !available) return;
    await this.dispatch(entry);
  }
  private entry(runId: string, action: RunAction): Entry | undefined {
    const id = key(runId, action);
    if (!this.#entries.has(id)) {
      if (this.#entries.size >= 64) return undefined;
      this.#entries.set(id, { runId, action, draft: '', sending: false, error: null });
    }
    return this.#entries.get(id);
  }
  private async dispatch(entry: Entry): Promise<void> {
    const attempt = entry.attempt!;
    const previous = entry.result;
    entry.sending = true; entry.error = null; this.changed();
    try {
      let result: RunCommandResult;
      if (attempt.operation === 'pauseRun' || attempt.operation === 'continueRun') result = await this.#bridge[attempt.operation](structuredClone(attempt.request));
      else if (attempt.operation === 'cancelRun' || attempt.operation === 'retryRun') result = await this.#bridge[attempt.operation](structuredClone(attempt.request));
      else if (attempt.operation === 'recoverRun') result = await this.#bridge.recoverRun(structuredClone(attempt.request));
      else if (attempt.operation === 'submitGuidance') result = await this.#bridge.submitGuidance(structuredClone(attempt.request));
      else throw new Error('INVALID_ACTION');
      entry.result = previous?.outcome === 'unknown' && result.outcome === 'not_sent' ? previous : structuredClone(result);
    } catch { entry.result = { outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' }; }
    finally { entry.sending = false; this.changed(); }
  }
  private changed(): void { this.#revision += 1; for (const listener of this.#listeners) listener(); }
}
