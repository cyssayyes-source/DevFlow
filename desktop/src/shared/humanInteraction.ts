interface FieldLabel { readonly title: string; readonly description?: string }
export type QuestionField = FieldLabel & (
  { readonly type: 'string'; readonly minLength?: number; readonly maxLength: number; readonly enum?: never }
  | { readonly type: 'string'; readonly enum: readonly string[] }
  | { readonly type: 'array'; readonly items: { readonly type: 'string'; readonly enum: readonly string[] };
      readonly minItems?: number; readonly maxItems: number; readonly uniqueItems: true }
  | { readonly type: 'boolean' }
  | { readonly type: 'number' | 'integer'; readonly minimum: number; readonly maximum: number }
);
export interface QuestionView {
  readonly question_id: string;
  readonly run_id: string;
  readonly question_revision: number;
  readonly version: number;
  readonly status: 'preparing' | 'pending' | 'answered' | 'skipped' | 'withdrawn' | 'expired';
  readonly prompt: string;
  readonly allow_skip: boolean;
  readonly expires_at?: string;
  readonly response_schema: {
    readonly type: 'object';
    readonly properties: Readonly<Record<string, QuestionField>>;
    readonly required: readonly string[];
    readonly additionalProperties: false;
  };
}
export type ReviewValue = { readonly type: 'text'; readonly value: string }
  | { readonly type: 'number'; readonly value: number }
  | { readonly type: 'boolean'; readonly value: boolean }
  | { readonly type: 'null' }
  | { readonly type: 'redacted'; readonly reason: 'credential' | 'project_secret' | 'sensitive_content' };
export interface ApprovalView {
  readonly id: string;
  readonly run_id: string;
  readonly call_id: string;
  readonly approval_revision: number;
  readonly version: number;
  readonly status: 'preparing' | 'pending' | 'approved' | 'denied' | 'invalidated' | 'expired';
  readonly binding_hash: string;
  readonly expires_at: string | null;
  readonly review: {
    readonly tool_name: string;
    readonly tool_version: number;
    readonly arguments_hash: string;
    readonly arguments_display: { readonly mode: 'inline'; readonly fields: readonly { readonly path: string; readonly value: ReviewValue }[] }
      | { readonly mode: 'reference'; readonly content_ref: { readonly artifact_id: string; readonly sha256: string;
          readonly size_bytes: number; readonly classification: 'redacted_projection' } };
    readonly cwd: string;
    readonly execution_policy_digest: string;
    readonly policy_summary: string;
    readonly permissions: readonly { readonly capability: string; readonly scope: 'workspace' | 'paths' | 'process';
      readonly paths?: readonly string[]; readonly description: string }[];
    readonly redaction_policy_version: string;
  };
}
