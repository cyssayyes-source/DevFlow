import type { ApprovalView, QuestionView } from './humanInteraction.js';

// Read projections of validated wire DTOs; unlisted fields are retained without widening IPC.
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
    readonly pause_status: 'active' | 'requested' | 'paused';
    readonly pause_generation: number;
    readonly blocking_question_id: string | null;
    readonly blocking_approval_id: string | null;
  };
  readonly question: QuestionView | null;
  readonly approval: ApprovalView | null;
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
