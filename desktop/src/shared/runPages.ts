import type { ArtifactView, ChangeSummaryView, CurrentValidationView, InputEntryView, MessageView, ToolSummaryView, ValidationRecordView } from './runProjection.js';

export type RunCollection = 'messages' | 'inputs' | 'tools' | 'changes' | 'validation' | 'artifacts' | 'currentValidation';
export interface RunPageRequest {
  readonly runId: string; readonly version: number; readonly sequence: number;
  readonly collection: RunCollection; readonly direction: 'first' | 'next'; readonly page: number;
}
export type RunPage = {
  readonly runId: string; readonly version: number; readonly sequence: number;
  readonly page: number; readonly hasMore: boolean;
} & ({ readonly collection: 'messages'; readonly items: readonly MessageView[] }
  | { readonly collection: 'inputs'; readonly items: readonly InputEntryView[] }
  | { readonly collection: 'tools'; readonly items: readonly ToolSummaryView[] }
  | { readonly collection: 'changes'; readonly items: readonly ChangeSummaryView[] }
  | { readonly collection: 'validation'; readonly items: readonly ValidationRecordView[] }
  | { readonly collection: 'currentValidation'; readonly items: readonly ValidationRecordView[];
      readonly applicability: Omit<CurrentValidationView, 'records' | 'next_cursor'> }
  | { readonly collection: 'artifacts'; readonly items: readonly ArtifactView[] });
export type RunPageResult = { readonly ok: true; readonly value: RunPage }
  | { readonly ok: false; readonly code: 'RUN_PAGE_INVALID' | 'RUN_PAGE_UNAVAILABLE' | 'RUN_PAGE_BUSY'
    | 'RUN_PAGE_CHANGED' | 'RUN_PAGE_END' | 'RUN_PAGE_INTERRUPTED' | 'RUN_PAGE_FAILED' };
export interface RunPageBridge { readRunPage(request: RunPageRequest): Promise<RunPageResult> }
