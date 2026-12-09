import type { ApprovalView, QuestionView } from './humanInteraction.js';
import type { RunAccounting } from './accountingDocuments.js';

// Read projections of validated wire DTOs; unlisted fields are retained without widening IPC.
interface RunSnapshotFacts {
  readonly [key: string]: unknown;
  readonly run: {
    readonly [key: string]: unknown;
    readonly id: string;
    readonly session_id: string;
    readonly workspace_id: string;
    readonly version: number;
    readonly last_event_seq: number;
    readonly status: string;
    readonly pause_status: 'active' | 'requested' | 'paused';
    readonly pause_generation: number;
    readonly blocking_question_id: string | null;
    readonly blocking_approval_id: string | null;
    readonly result_message_id?: string | null;
    readonly validation_status: ValidationStatus;
    readonly execution_mode: string;
    readonly provider_id: string;
    readonly model_id: string;
    readonly api_profile: string;
    readonly received_input_seq: number;
    readonly applied_input_seq: number;
    readonly context_revision: number;
    readonly error_summary?: string;
    readonly recovery_reason?: string;
  };
  readonly question: QuestionView | null;
  readonly approval: ApprovalView | null;
  readonly inputs: InputPageView;
  readonly messages: {
    readonly [key: string]: unknown;
    readonly items: readonly MessageView[];
    readonly next_cursor: string | null;
  };
  readonly tools: readonly ToolSummaryView[];
  readonly changes: readonly ChangeSummaryView[];
  readonly validation_records: readonly ValidationRecordView[];
  readonly next_tools_cursor: string | null;
  readonly next_changes_cursor: string | null;
  readonly next_validation_cursor: string | null;
}

export type RunSnapshotView = RunSnapshotFacts & (
  { readonly budget: BudgetView; readonly accounting?: never; readonly contract_version?: never }
  | { readonly contract_version: 'logical-observation.v1' | 'logical-observation.v2'; readonly accounting: RunAccounting; readonly budget?: never }
);

export type InputEntryView = { readonly id: string; readonly run_id: string; readonly input_seq: number;
  readonly message_id: string; readonly received_at: string; readonly payload_hash: string }
  & ({ readonly status: 'received' | 'applied'; readonly not_applied_reason?: never }
    | { readonly status: 'not_applied'; readonly not_applied_reason: string })
  & ({ readonly kind: 'guidance'; readonly text: string }
    | { readonly kind: 'answer'; readonly question_id: string; readonly question_revision: number }
      & ({ readonly disposition: 'skipped'; readonly values?: never }
        | { readonly disposition: 'submitted'; readonly values: Readonly<Record<string, unknown>> }));
export interface InputPageView {
  readonly items: readonly InputEntryView[]; readonly next_after_input_seq: number | null;
  readonly received_input_seq: number; readonly applied_input_seq: number; readonly context_revision: number;
}

export interface MessageView {
  readonly [key: string]: unknown;
  readonly id: string;
  readonly run_id: string | null;
  readonly version: number;
  readonly content?: string;
  readonly content_offset: number;
  readonly status: 'draft' | 'final' | 'partial';
  readonly role: 'user' | 'assistant';
  readonly usage_class: 'process' | 'run_result' | 'superseded';
  readonly source_model_step_id: string | null;
  readonly source_attempt_id: string | null;
  readonly source_input_entry_id: string | null;
  readonly context_revision: number | null;
  readonly based_input_seq: number | null;
  readonly superseded_reason: string | null;
  readonly partial_reason?: string;
  readonly content_ref?: string;
  readonly content_hash?: string;
}

export type ValidationStatus = 'passed' | 'failed' | 'not_run' | 'inconclusive';
interface BudgetUsage { readonly model_attempts: number; readonly tokens: number; readonly graph_steps: number; readonly active_seconds: number }
export interface BudgetView {
  readonly version: number;
  readonly limits: { readonly max_model_attempts: number; readonly max_attempts_per_step: number;
    readonly max_total_tokens: number; readonly max_output_tokens_per_attempt: number; readonly max_active_seconds: number;
    readonly deadline_seconds: number; readonly max_graph_steps: number };
  readonly consumed: BudgetUsage;
  readonly reserved: BudgetUsage;
  readonly deadline_at: string;
  readonly measurement_quality: 'measured' | 'estimated' | 'unknown';
}
export interface ToolSummaryView {
  readonly call_id: string; readonly tool_name: string; readonly tool_version: number;
  readonly status: 'planned' | 'started' | 'succeeded' | 'failed' | 'denied' | 'cancelled' | 'unknown';
  readonly context_revision: number; readonly based_input_seq: number; readonly summary?: string; readonly result_ref?: string;
}
export interface ChangeSummaryView {
  readonly change_set_id: string; readonly call_id: string; readonly status: 'planned' | 'applying' | 'applied' | 'partial' | 'failed' | 'unknown';
  readonly file_count: number; readonly summary?: string;
}
export interface ValidationRecordView {
  readonly id: string; readonly run_id: string; readonly call_id: string | null; readonly observed_result: ValidationStatus;
  readonly scope_hash: string; readonly environment_hash: string; readonly recorded_at: string; readonly result_ref?: string;
}

export interface CurrentValidationView {
  readonly run_id: string; readonly current_validation_status: ValidationStatus; readonly as_of: string;
  readonly scope_hash: string | null; readonly environment_hash: string | null; readonly reasons: readonly string[];
  readonly records: readonly ValidationRecordView[]; readonly next_cursor: string | null;
}

export interface ArtifactView {
  readonly id: string; readonly run_id: string; readonly kind: string;
  readonly content_hash: string; readonly size: number; readonly created_at: string;
  readonly classification: 'redacted_projection'; readonly source_artifact_id: string;
  readonly projection_rule_version: number; readonly media_type?: string; readonly display_name?: string;
}
export interface ArtifactPageView { readonly items: readonly ArtifactView[]; readonly next_cursor: string | null }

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
