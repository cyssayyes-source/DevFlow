import { isSafeNumber } from 'lossless-json';
import type { ApprovalView, QuestionField, QuestionView } from '../../../shared/humanInteraction.js';
import type { AnswerBody, ApprovalBody, RunCommandResult, RunControlBridge, TargetedRunCommand } from '../../../shared/runControl.js';
import type { RunStoreState } from '../../../shared/runProjection.js';

export type DraftValue = string | boolean | readonly string[];
export type Draft = Readonly<Record<string, DraftValue>>;
export type Interaction = { readonly kind: 'question'; readonly value: QuestionView }
  | { readonly kind: 'approval'; readonly value: ApprovalView };
type Attempt = { readonly operation: 'answerQuestion'; readonly request: TargetedRunCommand<AnswerBody> }
  | { readonly operation: 'decideApproval'; readonly request: TargetedRunCommand<ApprovalBody> };
interface Entry {
  readonly target: Interaction;
  draft: Draft;
  attempt?: Attempt;
  result?: RunCommandResult;
  sending: boolean;
  restored?: boolean;
  errors: readonly string[];
}

// Main validates the closed QuestionField contract. Check its value constraints
// directly here: compiling a dynamic schema would require CSP unsafe-eval.
function acceptsField(field: QuestionField, value: unknown): boolean {
  switch (field.type) {
    case 'string':
      if (typeof value !== 'string') return false;
      if (field.enum) return field.enum.includes(value);
      return [...value].length >= (field.minLength ?? 0) && [...value].length <= field.maxLength;
    case 'boolean': return typeof value === 'boolean';
    case 'array':
      return Array.isArray(value) && value.length >= (field.minItems ?? 0) && value.length <= field.maxItems
        && new Set(value).size === value.length && value.every((item) => typeof item === 'string' && field.items.enum.includes(item));
    case 'number':
    case 'integer':
      return typeof value === 'number' && Number.isFinite(value) && value >= field.minimum && value <= field.maximum
        && (field.type !== 'integer' || Number.isInteger(value));
    default: return false;
  }
}

export function interactionKey(target: Interaction): string {
  const value = target.value;
  return JSON.stringify([target.kind, value.run_id, target.kind === 'question' ? target.value.question_id : target.value.id,
    target.kind === 'question' ? target.value.question_revision : target.value.approval_revision, value.version]);
}

export function answerFromDraft(question: QuestionView, draft: Draft): { body: AnswerBody; errors: readonly string[] } {
  const values: Record<string, unknown> = Object.create(null);
  const invalid: string[] = [];
  for (const [key, field] of Object.entries(question.response_schema.properties)) {
    if (!Object.hasOwn(draft, key)) continue;
    const value = draft[key];
    if (field.type === 'integer' || field.type === 'number') {
      if (value === '') continue;
      const spelling = typeof value === 'string' ? value.trim() : '';
      if (!/^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(spelling)
        || !Number.isFinite(Number(spelling)) || !isSafeNumber(spelling)) { invalid.push(key); continue; }
      values[key] = Number(spelling);
    } else values[key] = value;
  }
  for (const [key, field] of Object.entries(question.response_schema.properties)) {
    if (Object.hasOwn(values, key) ? !acceptsField(field, values[key]) : question.response_schema.required.includes(key)) {
      invalid.push(key);
    }
  }
  const body: AnswerBody = { question_revision: question.question_revision, expected_question_version: question.version,
    disposition: 'submitted', values };
  if (new TextEncoder().encode(JSON.stringify(body)).length > 65_536) invalid.push('$size');
  return { body, errors: [...new Set(invalid)] };
}

export function interactionBlock(state: RunStoreState | null, target: Interaction, available: boolean): string | null {
  if (!available) return 'BACKEND_UNAVAILABLE';
  const snapshot = state?.snapshot;
  if (!snapshot || state.selection.runId !== target.value.run_id || snapshot.run.id !== target.value.run_id) return 'RUN_NOT_SELECTED';
  if (state.stale || !['streaming', 'connecting'].includes(state.connection)) return 'RUN_SNAPSHOT_STALE';
  const current: Interaction | null = target.kind === 'question'
    ? snapshot.question && { kind: 'question', value: snapshot.question }
    : snapshot.approval && { kind: 'approval', value: snapshot.approval };
  const expected = target.kind === 'question' ? 'waiting_input' : 'waiting_approval';
  const id = target.kind === 'question' ? target.value.question_id : target.value.id;
  const blocking = target.kind === 'question' ? snapshot.run.blocking_question_id : snapshot.run.blocking_approval_id;
  if (!current || interactionKey(current) !== interactionKey(target) || current.value.status !== 'pending'
    || snapshot.run.status !== expected || blocking !== id) return 'INTERACTION_CHANGED';
  return null;
}

/** Owned by the selected-workspace view, so hiding a panel cannot discard an uncertain request. */
export class HumanInteractionModel {
  readonly #bridge: Pick<RunControlBridge, 'answerQuestion' | 'decideApproval'>;
  readonly #newKey: () => string;
  readonly #entries = new Map<string, Entry>();
  readonly #verifiedApprovals = new Map<string, string>();
  readonly #listeners = new Set<() => void>();
  #revision = 0;
  constructor(bridge: Pick<RunControlBridge, 'answerQuestion' | 'decideApproval'>, newKey = () => crypto.randomUUID()) {
    this.#bridge = bridge;
    this.#newKey = newKey;
  }
  subscribe = (listener: () => void): (() => void) => { this.#listeners.add(listener); return () => { this.#listeners.delete(listener); }; };
  revision = (): number => this.#revision;
  setApprovalVerified(target: Interaction, verified: boolean): void {
    if (target.kind !== 'approval') return;
    const key = interactionKey(target);
    const before = this.#verifiedApprovals.get(key);
    if (verified && (this.#verifiedApprovals.has(key) || this.#verifiedApprovals.size < 32)) {
      this.#verifiedApprovals.set(key, JSON.stringify(target.value));
    }
    else this.#verifiedApprovals.delete(key);
    if (before !== this.#verifiedApprovals.get(key)) this.changed();
  }
  view(target: Interaction): Readonly<Entry> {
    return this.#entries.get(interactionKey(target)) ?? { target, draft: {}, sending: false,
      errors: this.#entries.size >= 32 ? ['$capacity'] : [] };
  }
  uncertain(runId: string): readonly Interaction[] {
    return [...this.#entries.values()].filter((entry) => entry.target.value.run_id === runId && entry.result?.outcome === 'unknown')
      .map((entry) => entry.target);
  }
  reconcile(state: RunStoreState | null): void {
    if (!state?.snapshot || state.stale || state.snapshot.run.id !== state.selection.runId) return;
    let removed = false;
    for (const [key, entry] of this.#entries) {
      if (entry.sending || entry.result?.outcome !== 'accepted' || entry.target.value.run_id !== state.selection.runId) continue;
      const current: Interaction | null = entry.target.kind === 'question'
        ? state.snapshot.question && { kind: 'question', value: state.snapshot.question }
        : state.snapshot.approval && { kind: 'approval', value: state.snapshot.approval };
      if (!current || interactionKey(current) !== key || current.value.status !== 'pending') {
        this.#entries.delete(key);
        removed = true;
      }
    }
    const approval = state.snapshot.approval;
    const currentApproval = approval ? interactionKey({ kind: 'approval', value: approval }) : null;
    for (const key of this.#verifiedApprovals.keys()) {
      if (key !== currentApproval) { this.#verifiedApprovals.delete(key); removed = true; }
    }
    if (removed) this.changed();
  }
  edit(target: Interaction, name: string, value: DraftValue | undefined): void {
    if (target.kind !== 'question' || !Object.hasOwn(target.value.response_schema.properties, name)) return;
    const entry = this.entry(target);
    if (!entry || entry.sending || ['unknown', 'accepted'].includes(entry.result?.outcome ?? '')) return;
    // All drafts are bounded before retention, including programmatic input.
    if (typeof value === 'string' && value.length > 16_384) return;
    if (Array.isArray(value) && (value.length > 32 || value.some((item) => typeof item !== 'string' || item.length > 512))) return;
    const draft = { ...entry.draft };
    if (value === undefined) delete draft[name]; else draft[name] = Array.isArray(value) ? Object.freeze([...value]) : value;
    entry.draft = Object.freeze(draft);
    entry.errors = [];
    this.changed();
  }
  async submit(state: RunStoreState | null, target: Interaction, available: boolean,
    action: 'submit' | 'skip' | 'approve' | 'deny'): Promise<void> {
    const entry = this.entry(target);
    if (!entry || entry.sending || ['accepted', 'unknown'].includes(entry.result?.outcome ?? '')) return;
    const block = interactionBlock(state, target, available);
    if (block) { entry.result = { outcome: 'not_sent', code: block }; this.changed(); return; }
    entry.restored = false;
    const common = { runId: target.value.run_id, idempotencyKey: this.#newKey() };
    if (target.kind === 'question') {
      if (action !== 'submit' && action !== 'skip') return;
      if (action === 'skip' && !target.value.allow_skip) return;
      const answer = answerFromDraft(target.value, entry.draft);
      if (action === 'submit' && answer.errors.length) { entry.errors = answer.errors; this.changed(); return; }
      entry.attempt = { operation: 'answerQuestion', request: { ...common, targetId: target.value.question_id,
        body: action === 'skip' ? { question_revision: target.value.question_revision,
          expected_question_version: target.value.version, disposition: 'skipped' } : answer.body } };
    } else {
      if (action !== 'approve' && action !== 'deny') return;
      if (action === 'approve' && target.value.review.arguments_display.mode !== 'inline'
        && this.#verifiedApprovals.get(interactionKey(target)) !== JSON.stringify(target.value)) return;
      entry.attempt = { operation: 'decideApproval', request: { ...common, targetId: target.value.id,
        body: { decision: action, approval_revision: target.value.approval_revision,
          expected_approval_version: target.value.version, expected_run_version: state!.snapshot!.run.version } } };
    }
    await this.dispatch(entry);
  }
  async retry(state: RunStoreState | null, target: Interaction, available: boolean): Promise<void> {
    const entry = this.#entries.get(interactionKey(target));
    if (!entry || entry.sending || entry.result?.outcome !== 'unknown' || !entry.attempt
      || !available || state?.selection.runId !== target.value.run_id) return;
    await this.dispatch(entry);
  }
  private entry(target: Interaction): Entry | undefined {
    const key = interactionKey(target);
    if (!this.#entries.has(key)) {
      if (this.#entries.size >= 32) return undefined;
      this.#entries.set(key, { target: structuredClone(target), draft: {}, errors: [], sending: false });
    }
    return this.#entries.get(key);
  }
  private async dispatch(entry: Entry): Promise<void> {
    const attempt = entry.attempt!;
    const previous = entry.result;
    entry.sending = true;
    entry.errors = [];
    this.changed();
    try {
      const result = attempt.operation === 'answerQuestion'
        ? await this.#bridge.answerQuestion(structuredClone(attempt.request))
        : await this.#bridge.decideApproval(structuredClone(attempt.request));
      if ('retained' in result && result.retained.operation === attempt.operation
        && result.retained.request.runId === attempt.request.runId && 'targetId' in result.retained.request
        && result.retained.request.targetId === attempt.request.targetId) {
        entry.attempt = structuredClone(result.retained) as Attempt;
        entry.restored = true;
        entry.result = { outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' };
        return;
      }
      entry.result = previous?.outcome === 'unknown' && result.outcome === 'not_sent' ? previous : result;
    } catch { entry.result = { outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' }; }
    finally { entry.sending = false; this.changed(); }
  }
  private changed(): void { this.#revision += 1; for (const listener of this.#listeners) listener(); }
}
