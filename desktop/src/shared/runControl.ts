export interface RunCommand<Body> {
  readonly runId: string;
  readonly idempotencyKey: string;
  readonly body: Body;
}
export interface TargetedRunCommand<Body> extends RunCommand<Body> { readonly targetId: string }
export interface PauseBody { readonly expected_pause_generation: number }
export interface VersionBody { readonly expected_run_version: number }
export interface GuidanceBody { readonly kind: 'guidance'; readonly text: string }
export type AnswerBody = { readonly question_revision: number; readonly expected_question_version: number }
  & ({ readonly disposition: 'skipped' } | { readonly disposition: 'submitted'; readonly values: Readonly<Record<string, unknown>> });
export interface ApprovalBody extends VersionBody {
  readonly decision: 'approve' | 'deny';
  readonly approval_revision: number;
  readonly expected_approval_version: number;
}
export type RecoveryBody = VersionBody & ({ readonly action: 'recheck' | 'finish_failed'; readonly explanation?: string }
  | { readonly action: 'resolve_call'; readonly call_id: string; readonly judgment: 'not_started' | 'completed' | 'stopped' | 'unknown';
    readonly evidence_refs: readonly string[]; readonly explanation: string });

export type RunCommandResult = { readonly outcome: 'accepted'; readonly status: number; readonly receipt: unknown }
  | { readonly outcome: 'not_sent' | 'rejected' | 'unknown'; readonly code: string }
  | { readonly outcome: 'not_sent'; readonly code: 'COMMAND_OUTCOME_PENDING'; readonly retained: RetainedRunCommand };

export type RetainedRunCommand = {
  [Operation in keyof RunControlBridge]: { readonly operation: Operation; readonly request: Parameters<RunControlBridge[Operation]>[0] }
}[keyof RunControlBridge];

export interface RunControlBridge {
  pauseRun(request: RunCommand<PauseBody>): Promise<RunCommandResult>;
  continueRun(request: RunCommand<PauseBody>): Promise<RunCommandResult>;
  submitGuidance(request: RunCommand<GuidanceBody>): Promise<RunCommandResult>;
  answerQuestion(request: TargetedRunCommand<AnswerBody>): Promise<RunCommandResult>;
  cancelRun(request: RunCommand<VersionBody>): Promise<RunCommandResult>;
  decideApproval(request: TargetedRunCommand<ApprovalBody>): Promise<RunCommandResult>;
  recoverRun(request: RunCommand<RecoveryBody>): Promise<RunCommandResult>;
  retryRun(request: RunCommand<VersionBody>): Promise<RunCommandResult>;
}
