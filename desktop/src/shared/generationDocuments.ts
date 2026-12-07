import type { RunSnapshotView } from './runProjection.js';

export interface IntentReference {
  readonly instance_id: string; readonly intent_id: string; readonly sha256: string; readonly confirmation_scope: string;
}
export type GenerationProviderId = 'openai' | 'deepseek';
export type GenerationApiProfile = 'openai.responses.v1' | 'deepseek.chat-completions.v1';
export type GenerationExecutionMode = 'controlled_local' | 'isolated_container';
export interface GenerationBudget {
  readonly max_model_attempts: number; readonly max_attempts_per_step: number; readonly max_total_tokens: number;
  readonly max_output_tokens_per_attempt: number; readonly max_active_seconds: number;
  readonly deadline_seconds: number; readonly max_graph_steps: number;
}
export interface GenerationRunRequest {
  readonly text: string; readonly execution_mode: GenerationExecutionMode;
  readonly model: { readonly provider_id: GenerationProviderId; readonly model_id: string;
    readonly api_profile: GenerationApiProfile; readonly configuration_ref?: string };
  readonly budget: GenerationBudget; readonly source_message_ids?: readonly string[];
}
export interface PrepareRequest {
  readonly instance_id: string; readonly session_id: string; readonly idempotency_key: string;
  readonly confirmation_scope: string; readonly request: GenerationRunRequest;
}
export interface ProviderBinding {
  readonly config_id: string; readonly config_version: number; readonly provider_id: GenerationProviderId;
  readonly api_profile: GenerationApiProfile; readonly endpoint: string; readonly credential_ref: string;
  readonly purpose: 'generation'; readonly trusted_local_development: false;
}
export interface GenerationModelProfile {
  readonly provider_id: GenerationProviderId; readonly model_id: string; readonly api_profile: GenerationApiProfile;
  readonly config_version: number; readonly adapter_version: string; readonly capability_version: string;
}
export interface PreparedGeneration {
  readonly instance_id: string; readonly intent: IntentReference; readonly created_at: string; readonly expires_at: string;
  readonly idempotency_key: string; readonly session_id: string; readonly workspace_id: string;
  readonly canonical_root: string; readonly root_identity: string; readonly request: GenerationRunRequest;
  readonly provider_binding: ProviderBinding; readonly model_profile: GenerationModelProfile;
  readonly thinking: boolean; readonly streaming: boolean; readonly capabilities: readonly string[];
  readonly permission_preset: 'ask'; readonly profile_id: string; readonly profile_version: number; readonly profile_sha256: string;
  readonly sources: readonly { readonly id: string; readonly version: number; readonly content_hash: string }[];
  readonly tool_catalog: { readonly catalog_id: string; readonly version: number; readonly catalog_digest: string;
    readonly manifest_ref: { readonly artifact_id: string; readonly sha256: string; readonly size_bytes: number;
      readonly classification: 'restricted_raw' | 'redacted_projection' } };
  readonly execution_mode: GenerationExecutionMode; readonly status: GenerationStatus;
}
export interface ConfirmRequest {
  readonly instance_id: string; readonly intent: IntentReference; readonly confirmation_id: string; readonly secret: string;
}
export interface ResolveRequest { readonly instance_id: string; readonly intent: IntentReference }
export interface RevokeRequest extends ResolveRequest { readonly expected_run_version: number | null; readonly idempotency_key: string }
export interface GenerationStatus {
  readonly instance_id: string; readonly intent: IntentReference; readonly state: 'prepared' | 'consumed' | 'revoked';
  readonly expired: boolean; readonly confirmable: boolean; readonly run: RunSnapshotView['run'] | null;
  readonly credential_state: 'absent' | 'installed' | 'blocked' | 'unavailable';
  readonly authorization: 'unconsumed' | 'active' | 'revoked'; readonly confirmation_id: string | null;
  readonly operation_pending: boolean; readonly worker_state: 'not_received' | 'running' | 'finished' | 'unavailable';
  readonly execution: 'not_started' | 'starting' | 'started' | 'failed' | 'unavailable';
  readonly error_code: string | null; readonly observation_id: number;
}
export interface GenerationDocuments {
  readonly IntentReference: IntentReference; readonly PrepareRequest: PrepareRequest; readonly PreparedGeneration: PreparedGeneration;
  readonly ConfirmRequest: ConfirmRequest; readonly ResolveRequest: ResolveRequest; readonly RevokeRequest: RevokeRequest;
  readonly GenerationStatus: GenerationStatus; readonly Error: { readonly error_code: string };
}
export type GenerationKind = keyof GenerationDocuments;
