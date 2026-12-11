export interface MemoryDraft {
  readonly title: string;
  readonly content: string;
  readonly applies_when: string;
  readonly keywords?: string;
  readonly expires_at?: string;
}

export type MemoryReviewAction = 'accept' | 'replace' | 'keep_both' | 'keep_existing' | 'forget_both' | 'reject';

export interface MemoryCandidateView {
  readonly id: string;
  readonly details: MemoryDraft | null;
  readonly sourcePaths: readonly string[];
  readonly review: 'add' | 'duplicate' | 'conflict' | 'closed';
  readonly related: readonly [string, number] | null;
  readonly source: {
    readonly runId: string;
    readonly status: 'succeeded' | 'failed' | 'cancelled';
    readonly validationStatus: 'not_run' | 'passed' | 'failed' | 'inconclusive';
    readonly resultMessageId: string;
  };
}

type InWorkspace<T> = T & { readonly workspaceId: string };
export type MemoryCandidateRequest = InWorkspace<
  | { readonly operation: 'list' }
  | { readonly operation: 'propose'; readonly runId: string; readonly sourcePaths: readonly string[]; readonly details: MemoryDraft }
  | { readonly operation: 'review'; readonly candidateId: string; readonly action: MemoryReviewAction;
      readonly requestId: string; readonly edited?: MemoryDraft }
  | { readonly operation: 'get'; readonly memoryId: string; readonly revision: number }
>;

export type MemoryCandidateResult =
  | { readonly ok: true; readonly operation: 'list'; readonly candidates: readonly MemoryCandidateView[] }
  | { readonly ok: true; readonly operation: 'propose'; readonly candidate: MemoryCandidateView }
  | { readonly ok: true; readonly operation: 'review' }
  | { readonly ok: true; readonly operation: 'get'; readonly details: MemoryDraft }
  | { readonly ok: false; readonly code: string; readonly uncertain?: boolean };

export interface MemoryCandidateBridge {
  manageMemoryCandidates(request: MemoryCandidateRequest): Promise<MemoryCandidateResult>;
}
