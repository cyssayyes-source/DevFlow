import type { ReviewValue } from './humanInteraction.js';

export interface ApprovalDisplay {
  readonly format: 'devflow.approval-display.v1';
  readonly arguments_hash: string;
  readonly redaction_policy_version: string;
  readonly complete: true;
  readonly containers: readonly { readonly path: string; readonly type: 'object' | 'array'; readonly size: number }[];
  readonly fields: readonly { readonly path: string; readonly value: ReviewValue }[];
}
