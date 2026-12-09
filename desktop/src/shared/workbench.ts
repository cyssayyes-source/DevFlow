import type { MessageView, RunSelection, RunSnapshotView } from './runProjection.js';

export interface WorkspaceView {
  readonly id: string; readonly name: string; readonly canonical_root: string; readonly created_at: string;
}
export interface SessionView {
  readonly id: string; readonly workspace_id: string; readonly title: string;
  readonly created_at: string; readonly archived_at: string | null;
  readonly current_run: RunSnapshotView['run'] | null;
}
export interface WorkbenchPage<T> { readonly items: readonly T[]; readonly next_cursor: string | null }
export interface WorkbenchQuery { readonly cursor?: string; readonly limit?: number }
export interface SessionMessageQuery extends WorkbenchQuery { readonly sessionId: string }
export type SessionRunReadResult = { readonly ok: true; readonly snapshot: RunSnapshotView }
  | { readonly ok: false; readonly code: string };
export type WorkbenchPageQuery = WorkbenchQuery;
export type WorkbenchReadResult<T> = { readonly ok: true; readonly page: WorkbenchPage<T> } | { readonly ok: false; readonly code: string };
export type WorkbenchCreateResult<T> = { readonly outcome: 'accepted'; readonly value: T }
  | { readonly outcome: 'not_sent' | 'rejected' | 'unknown'; readonly code: string };
export interface WorkspaceCreate { readonly requestId: string; readonly selectionId: string; readonly name: string }
export interface SessionCreate { readonly requestId: string; readonly workspaceId: string; readonly title: string }
export interface WorkbenchBridge {
  listSessionMessages(query: SessionMessageQuery): Promise<WorkbenchReadResult<MessageView>>;
  getSessionRunSnapshot(selection: RunSelection): Promise<SessionRunReadResult>;
  listWorkspaces(query: WorkbenchQuery): Promise<WorkbenchReadResult<WorkspaceView>>;
  listSessions(query: WorkbenchQuery): Promise<WorkbenchReadResult<SessionView>>;
  createWorkspace(request: WorkspaceCreate): Promise<WorkbenchCreateResult<WorkspaceView>>;
  createSession(request: SessionCreate): Promise<WorkbenchCreateResult<SessionView>>;
}
