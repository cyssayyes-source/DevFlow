import { createHash } from 'node:crypto';
import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { LogicalObservationCodec } from './logicalObservationCodec.js';
import { checkContractJson } from './contractJson.js';
import { BackendHttpError, BackendTransportError, type BackendHttpTransport, type BackendRequest } from './httpTransport.js';
import { canonicalLifecycleJson, freezeLifecycle, type Readiness } from './lifecycleCodec.js';
import type { RunStoreState } from '../../shared/runProjection.js';
import type { RunControlBridge, RunCommandResult, RetainedRunCommand } from '../../shared/runControl.js';
import type { ApprovalView } from '../../shared/humanInteraction.js';

export type RunControlOperation = keyof RunControlBridge;
const operations: readonly RunControlOperation[] = ['pauseRun', 'continueRun', 'submitGuidance', 'answerQuestion',
  'cancelRun', 'decideApproval', 'recoverRun', 'retryRun'];
interface Command {
  readonly runId: string;
  readonly idempotencyKey: string;
  readonly targetId?: string;
  readonly body: Readonly<Record<string, unknown>>;
}
interface Entry {
  readonly fingerprint: string;
  readonly scope: string;
  readonly retained: RetainedRunCommand;
  deliveryInterrupted?: boolean;
  task?: Promise<RunCommandResult>;
  result?: RunCommandResult;
}
export interface RunControlSource {
  state(): RunStoreState | undefined;
  available?(): boolean;
  recoveryAvailable?(): boolean;
  readiness(signal: AbortSignal): Promise<Readiness>;
  refresh(): void;
  referenceApprovalVerified?(approval: ApprovalView): boolean;
}
const fail = (code: string): RunCommandResult => Object.freeze({ outcome: 'not_sent', code });

/** Main-only command owner. A receipt is not a Run transition or evidence of completed work. */
export class RunControlBroker {
  readonly #transport: Pick<BackendHttpTransport, 'request'>;
  readonly #source: RunControlSource;
  readonly #codec = new FrozenV2BackendContractCodec();
  readonly #entries = new Map<string, Entry>();
  readonly #active = new Set<AbortController>();
  #closed = false;

  constructor(transport: Pick<BackendHttpTransport, 'request'>, source: RunControlSource) {
    this.#transport = transport;
    this.#source = source;
  }

  async execute(operation: RunControlOperation, input: unknown): Promise<RunCommandResult> {
    if (this.#closed || this.#source.available?.() === false) return fail('BACKEND_UNAVAILABLE');
    if (!operations.includes(operation)) return fail('INVALID_COMMAND');
    let command: Command;
    let request: BackendRequest;
    let fingerprint: string;
    try {
      // Validate before cloning/hashing; schema/JSON limits also reject getters and cyclic objects.
      checkContractJson(input);
      if (!input || typeof input !== 'object' || Array.isArray(input)) return fail('INVALID_COMMAND');
      if (Object.keys(input).some((key) => !['runId', 'idempotencyKey', 'targetId', 'body'].includes(key))) return fail('INVALID_COMMAND');
      command = input as Command;
      if (typeof command.runId !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(command.runId)) return fail('INVALID_COMMAND');
      const targeted = operation === 'answerQuestion' || operation === 'decideApproval';
      if (targeted !== Object.hasOwn(command, 'targetId')) return fail('INVALID_COMMAND');
      request = { operation, id: targeted ? command.targetId! : command.runId,
        idempotencyKey: command.idempotencyKey, body: command.body };
      this.#codec.validateRequest(request);
      command = structuredClone(command);
      request = structuredClone(request);
      fingerprint = createHash('sha256').update(canonicalLifecycleJson({ runId: command.runId, request })).digest('hex');
    } catch { return fail('INVALID_COMMAND'); }
    // A retry creates another Run; ordinary controls cannot supply its native generation confirmation.
    if (operation === 'retryRun') return fail('GENERATION_CONFIRMATION_REQUIRED');
    if (operation === 'recoverRun' && this.#source.recoveryAvailable?.() !== true) return fail('RECOVERY_UNAVAILABLE');
    const state = this.#source.state();
    if (!state?.snapshot || state.selection.runId !== command.runId || state.snapshot.run.id !== command.runId) return fail('RUN_NOT_SELECTED');
    const previous = this.#entries.get(command.idempotencyKey);
    if (previous && previous.fingerprint !== fingerprint) return fail('IDEMPOTENCY_KEY_REUSED');
    if (previous?.task) return previous.task;
    if (previous?.result && previous.result.outcome !== 'unknown') return previous.result;
    // Main outlives renderer reloads; a new key cannot replace its unresolved original.
    const scope = canonicalLifecycleJson([state.selection.workspaceId, state.selection.sessionId, command.runId, operation,
      command.targetId ?? null, operation === 'answerQuestion' ? [command.body.question_revision, command.body.expected_question_version]
        : operation === 'decideApproval' ? [command.body.approval_revision, command.body.expected_approval_version] : null]);
    if (!previous) {
      const pending = [...this.#entries.values()].find((entry) => entry.scope === scope
        && (entry.task || entry.result?.outcome === 'unknown' || entry.deliveryInterrupted));
      if (pending?.task) return fail('COMMAND_IN_FLIGHT');
      if (pending) return freezeLifecycle({ outcome: 'not_sent', code: 'COMMAND_OUTCOME_PENDING', retained: structuredClone(pending.retained) });
    }
    if (!previous && operation !== 'cancelRun' && (state.stale || state.connection === 'blocked')) return fail('RUN_SNAPSHOT_STALE');
    if (!previous && !this.matchesSnapshot(operation, command, state)) return fail('COMMAND_VERSION_CHANGED');
    if (this.#active.size >= 4) return fail('COMMAND_BUSY');
    if (!previous && this.#entries.size >= 64) {
      const disposable = [...this.#entries].find(([, entry]) => entry.result && entry.result.outcome !== 'unknown' && !entry.deliveryInterrupted);
      if (!disposable) return fail('COMMAND_HISTORY_FULL');
      this.#entries.delete(disposable[0]);
    }
    const entry = previous ?? { fingerprint, scope, retained: freezeLifecycle({ operation, request: structuredClone(command) } as RetainedRunCommand) };
    const priorResult = entry.result;
    this.#entries.set(command.idempotencyKey, entry);
    const controller = new AbortController();
    this.#active.add(controller);
    entry.task = this.dispatch(request, command, operation, state, previous !== undefined, controller.signal)
      .then((result) => {
        entry.result = result.outcome === 'not_sent' && priorResult?.outcome === 'unknown' ? priorResult : freezeLifecycle(result);
        // Local failures made no request and do not consume the idempotency key.
        if (result.outcome === 'not_sent' && !previous) this.#entries.delete(command.idempotencyKey);
        return freezeLifecycle(result);
      }).finally(() => { entry.task = undefined; this.#active.delete(controller); });
    return entry.task;
  }

  /** Abort pending requests on navigation. Their outcomes may still be unknown on the server. */
  async close(): Promise<void> {
    this.#closed = true;
    for (const controller of this.#active) controller.abort();
    await Promise.all([...this.#entries.values()].map((entry) => entry.task));
  }

  /** IPC can lose a known receipt while the original command still needs confirmation. */
  receiptDelivery(input: unknown, delivered: boolean): void {
    if (!input || typeof input !== 'object' || !('idempotencyKey' in input) || typeof input.idempotencyKey !== 'string') return;
    const entry = this.#entries.get(input.idempotencyKey);
    if (entry?.result?.outcome === 'accepted') entry.deliveryInterrupted = !delivered;
  }

  private matchesSnapshot(operation: RunControlOperation, command: Command, state: RunStoreState): boolean {
    const snapshot = state.snapshot!;
    const body = command.body;
    if ('expected_run_version' in body && body.expected_run_version !== snapshot.run.version) return false;
    if ('expected_pause_generation' in body && body.expected_pause_generation !== snapshot.run.pause_generation) return false;
    if (operation === 'answerQuestion') {
      const question = snapshot.question as { question_id: string; question_revision: number; version: number; status: string } | null;
      return Boolean(question && question.question_id === command.targetId && snapshot.run.blocking_question_id === command.targetId
        && question.status === 'pending' && question.question_revision === body.question_revision && question.version === body.expected_question_version);
    }
    if (operation === 'decideApproval') {
      const approval = snapshot.approval as { id: string; approval_revision: number; version: number; status: string } | null;
      return Boolean(approval && approval.id === command.targetId && snapshot.run.blocking_approval_id === command.targetId
        && approval.status === 'pending' && approval.approval_revision === body.approval_revision && approval.version === body.expected_approval_version);
    }
    return true;
  }

  private matchesInteractionReceipt(operation: RunControlOperation, command: Command, receipt: Record<string, unknown>): boolean {
    if (operation === 'answerQuestion') {
      const input = receipt.input as Record<string, unknown>;
      return input.kind === 'answer' && input.question_id === command.targetId
        && input.question_revision === command.body.question_revision && input.disposition === command.body.disposition
        && (input.disposition === 'skipped' || canonicalLifecycleJson(input.values) === canonicalLifecycleJson(command.body.values));
    }
    if (operation === 'decideApproval') {
      const approval = receipt.approval as Record<string, unknown>;
      return approval.id === command.targetId && approval.approval_revision === command.body.approval_revision
        && approval.decision === command.body.decision;
    }
    return true;
  }

  private async dispatch(request: BackendRequest, command: Command, operation: RunControlOperation,
    initial: RunStoreState, retryUnknown: boolean, signal: AbortSignal): Promise<RunCommandResult> {
    let sent = false;
    try {
      // Cancellation must still reach runtime's emergency stop path during storage/reconcile faults.
      if (operation !== 'cancelRun') {
        const ready = await this.#source.readiness(signal);
        if (!ready.compatible) return fail('PROTOCOL_INCOMPATIBLE');
      }
      if (signal.aborted || this.#closed) return fail('COMMAND_CANCELLED');
      const current = this.#source.state();
      if (!current?.snapshot || current.selection.runId !== command.runId
        || current.selection !== initial.selection) return fail('RUN_NOT_SELECTED');
      if (this.#source.available?.() === false) return fail('BACKEND_UNAVAILABLE');
      if (operation === 'recoverRun' && this.#source.recoveryAvailable?.() !== true) return fail('RECOVERY_UNAVAILABLE');
      if (!retryUnknown && ((current.stale && operation !== 'cancelRun') || !this.matchesSnapshot(operation, command, current))) return fail('COMMAND_VERSION_CHANGED');
      if (!retryUnknown && operation === 'decideApproval' && command.body.decision === 'approve') {
        const approval = current.snapshot.approval;
        if (approval?.review.arguments_display.mode === 'reference' && !this.#source.referenceApprovalVerified?.(approval)) {
          return fail('APPROVAL_REVIEW_REQUIRED');
        }
      }
      sent = true;
      const response = await this.#transport.request(request, { signal });
      const codec = initial.snapshot?.contract_version === 'logical-observation.v2'
        ? new LogicalObservationCodec('logical-observation.v2') : this.#codec;
      codec.validateResponse(operation, response.status, response.body);
      const receipt = response.body as Record<string, unknown>;
      if (operation === 'decideApproval' && initial.snapshot?.contract_version === 'logical-observation.v2') {
        const approval = receipt.approval as ApprovalView, original = initial.snapshot.approval;
        if (!original || approval.call_id !== original.call_id || approval.binding_hash !== original.binding_hash
          || canonicalLifecycleJson(approval.review) !== canonicalLifecycleJson(original.review)) {
          throw new BackendTransportError('BACKEND_INVALID_RESPONSE');
        }
      }
      const run = (receipt.run ?? receipt) as Record<string, unknown>;
      if (run.session_id !== initial.selection.sessionId || run.workspace_id !== initial.selection.workspaceId
        || (operation === 'retryRun' ? run.retry_of_run_id !== command.runId || run.id === command.runId : run.id !== command.runId)
        || !this.matchesInteractionReceipt(operation, command, receipt)) {
        throw new BackendTransportError('BACKEND_INVALID_RESPONSE');
      }
      return { outcome: 'accepted', status: response.status, receipt: structuredClone(response.body) };
    } catch (error) {
      if (!sent) return fail('BACKEND_NOT_READY');
      if (error instanceof BackendHttpError && error.status < 500) {
        try { this.#codec.validateResponse(operation, error.status, error.body); }
        catch { return { outcome: 'unknown', code: 'BACKEND_INVALID_RESPONSE' }; }
        const code = (error.body as { error?: { code?: string } })?.error?.code;
        return { outcome: 'rejected', code: code ?? `BACKEND_HTTP_${error.status}` };
      }
      return { outcome: 'unknown', code: error instanceof BackendTransportError ? error.code : 'COMMAND_OUTCOME_UNKNOWN' };
    } finally {
      if (sent) {
        try { this.#source.refresh(); }
        catch { /* Refresh failure must not rewrite the result of an already dispatched command. */ }
      }
    }
  }
}
