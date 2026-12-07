import type { GenerationModelProfile, GenerationProviderId, PreparedGeneration, ProviderBinding } from './generationDocuments.js';

export type SelectionMode = 'registered_only' | 'current_on_prepare';
export interface Proposal {
  readonly config_id: string; readonly expected_version: number | null; readonly provider_id: GenerationProviderId;
  readonly endpoint: string; readonly credential_ref: string; readonly model_id: string;
  readonly thinking: boolean; readonly streaming: boolean;
}
export interface RegisterRequest { readonly instance_id: string; readonly idempotency_key: string; readonly proposal: Proposal }
export interface RevokeRequest {
  readonly instance_id: string; readonly idempotency_key: string; readonly config_id: string; readonly expected_version: number;
}
export interface GetRequest { readonly instance_id: string; readonly config_id: string; readonly version: number | null }
export interface ListRequest { readonly instance_id: string; readonly after: string; readonly limit: number }
export interface HistoryRequest { readonly instance_id: string; readonly config_id: string; readonly after_version: number; readonly limit: number }
export interface ProfilePolicy {
  readonly policy_id: string; readonly version: number; readonly max_output_tokens: number;
  readonly timeout_seconds: number; readonly max_tool_calls: number;
}
export interface ProfileRecord {
  readonly proposal: Proposal; readonly provider_binding: ProviderBinding; readonly model_profile: GenerationModelProfile;
  readonly profile_id: string; readonly profile_version: number; readonly profile_sha256: string;
  readonly policy: ProfilePolicy; readonly tool_catalog: PreparedGeneration['tool_catalog'];
  readonly capabilities: readonly string[]; readonly created_at: string; readonly status: 'current' | 'historical' | 'revoked';
  readonly revoked_at: string | null;
}
export interface MutationReceipt {
  readonly action: 'register' | 'revoke'; readonly idempotency_key: string; readonly config_id: string;
  readonly config_version: number; readonly profile_sha256: string; readonly completed_at: string;
}
export interface MutationResult {
  readonly instance_id: string; readonly selection_mode: SelectionMode;
  readonly receipt: MutationReceipt | null; readonly record: ProfileRecord | null;
}
export interface RecordResult { readonly instance_id: string; readonly selection_mode: SelectionMode; readonly record: ProfileRecord | null }
export interface ProfilePage {
  readonly instance_id: string; readonly selection_mode: SelectionMode;
  readonly items: readonly ProfileRecord[]; readonly next_after: string | null;
}
export interface ProfileHistory {
  readonly instance_id: string; readonly selection_mode: SelectionMode; readonly config_id: string;
  readonly items: readonly ProfileRecord[]; readonly next_after_version: number | null;
}
export interface ProfilesErrorDocument { readonly error_code: string }
export type { ProfilesErrorDocument as Error };
export interface ProfilesDocuments {
  readonly Proposal: Proposal; readonly RegisterRequest: RegisterRequest; readonly RevokeRequest: RevokeRequest;
  readonly GetRequest: GetRequest; readonly ListRequest: ListRequest; readonly HistoryRequest: HistoryRequest;
  readonly ProfileRecord: ProfileRecord; readonly MutationReceipt: MutationReceipt; readonly MutationResult: MutationResult;
  readonly RecordResult: RecordResult; readonly ProfilePage: ProfilePage; readonly ProfileHistory: ProfileHistory;
  readonly Error: ProfilesErrorDocument;
}
export type ProfilesKind = keyof ProfilesDocuments;
