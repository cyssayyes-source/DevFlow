import type { ApprovalDisplay } from './approvalDisplay.js';

export interface ApprovalReviewRequest {
  readonly runId: string; readonly approvalId: string; readonly revision: number;
  readonly version: number; readonly bindingHash: string;
}
export type ApprovalReviewResult = { readonly ok: true; readonly request: ApprovalReviewRequest; readonly document: ApprovalDisplay }
  | { readonly ok: false; readonly code: 'APPROVAL_REVIEW_INVALID' | 'APPROVAL_REVIEW_UNAVAILABLE' | 'APPROVAL_REVIEW_BUSY'
    | 'APPROVAL_REVIEW_CHANGED' | 'APPROVAL_REVIEW_INTERRUPTED' | 'APPROVAL_REVIEW_FAILED' };
export interface ApprovalReviewBridge { readApprovalReview(request: ApprovalReviewRequest): Promise<ApprovalReviewResult> }
