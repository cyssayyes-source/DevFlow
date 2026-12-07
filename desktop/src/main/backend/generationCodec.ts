import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import type { RunSnapshotView } from '../../shared/runProjection.js';
import { checkContractJson, decodeContractJson } from './contractJson.js';
import { frozenSchemas } from './frozenContracts.generated.js';
import { generationDependencySchemas, generationSchema } from './generationContracts.generated.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';

export const GENERATION_CAPABILITY = 'desktop-generation.v1';
export const GENERATION_MAX_REQUEST_BYTES = 16_384;
export const GENERATION_MAX_RESPONSE_BYTES = 262_144;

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

export class GenerationError extends Error {
  constructor(readonly code: string) { super(code); this.name = 'GenerationError'; }
}

const kinds: readonly GenerationKind[] = ['IntentReference', 'PrepareRequest', 'PreparedGeneration', 'ConfirmRequest',
  'ResolveRequest', 'RevokeRequest', 'GenerationStatus', 'Error'];
let validators: ReadonlyMap<GenerationKind, ValidateFunction> | undefined;
function compiled(): ReadonlyMap<GenerationKind, ValidateFunction> {
  if (validators) return validators;
  const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, validateFormats: true,
    coerceTypes: false, useDefaults: false, removeAdditional: false, loopRequired: 32, loopEnum: 32 });
  addFormats.default(ajv);
  for (const schema of frozenSchemas) ajv.addSchema(schema);
  for (const schema of generationDependencySchemas) ajv.addSchema(schema);
  ajv.addSchema(generationSchema);
  validators = new Map(kinds.map((kind) => [kind, ajv.compile({ $ref: `${generationSchema.$id}#/$defs/${kind}` })]));
  return validators;
}

function limit(kind: GenerationKind): number {
  if (!kinds.includes(kind)) throw new GenerationError('GENERATION_INVALID_DOCUMENT');
  return kind === 'PreparedGeneration' || kind === 'GenerationStatus' ? GENERATION_MAX_RESPONSE_BYTES : GENERATION_MAX_REQUEST_BYTES;
}
function exactNumbers(value: unknown): void {
  if (typeof value === 'number' && !Number.isSafeInteger(value)) throw new Error();
  if (value && typeof value === 'object') for (const child of Object.values(value)) exactNumbers(child);
}
function statusFacts(value: GenerationStatus): void {
  const run = value.run;
  if (run && (run.applied_input_seq > run.received_input_seq || (run.status === 'succeeded'
    && (run.applied_input_seq !== run.received_input_seq || run.cancel_requested_at != null)))) throw new Error();
}

/** Strict wire validation only. Neither a prepared summary nor a status grants execution permission. */
export class GenerationCodec {
  readonly #validators = compiled();

  validate<K extends GenerationKind>(kind: K, value: unknown): void {
    try {
      const maximum = limit(kind);
      checkContractJson(value, { maxBytes: maximum, maxNodes: 100_000, maxDepth: 64 });
      if (!this.#validators.get(kind)?.(value)) throw new Error();
      exactNumbers(value);
      if (kind === 'GenerationStatus') statusFacts(value as GenerationStatus);
      if (kind === 'PreparedGeneration') {
        const prepared = value as PreparedGeneration;
        statusFacts(prepared.status);
        const binding = prepared.provider_binding, profile = prepared.model_profile, selection = prepared.request.model;
        if (binding.provider_id !== profile.provider_id || binding.api_profile !== profile.api_profile
          || binding.config_version !== profile.config_version || selection.provider_id !== profile.provider_id
          || selection.api_profile !== profile.api_profile || selection.model_id !== profile.model_id
          || (selection.configuration_ref !== undefined && selection.configuration_ref !== binding.config_id)
          || prepared.execution_mode !== prepared.request.execution_mode || prepared.instance_id !== prepared.status.instance_id
          || canonicalLifecycleJson(prepared.intent) !== canonicalLifecycleJson(prepared.status.intent)
          || canonicalLifecycleJson(prepared.sources.map((source) => source.id)) !== canonicalLifecycleJson(prepared.request.source_message_ids ?? [])) throw new Error();
      }
      if (Buffer.byteLength(canonicalLifecycleJson(value), 'utf8') > maximum) throw new Error();
    } catch { throw new GenerationError('GENERATION_INVALID_DOCUMENT'); }
  }

  encode<K extends GenerationKind>(kind: K, value: unknown): Buffer {
    this.validate(kind, value);
    return Buffer.from(canonicalLifecycleJson(value), 'utf8');
  }

  decode<K extends GenerationKind>(kind: K, bytes: Uint8Array): GenerationDocuments[K] {
    let value: unknown;
    try {
      const maximum = limit(kind);
      if (!(bytes instanceof Uint8Array) || bytes.byteLength > maximum) throw new Error();
      value = decodeContractJson(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes), {
        integerNumbersOnly: true, limits: { maxBytes: maximum, maxNodes: 100_000, maxDepth: 64 },
      });
    } catch { throw new GenerationError('GENERATION_INVALID_DOCUMENT'); }
    this.validate(kind, value);
    return freezeLifecycle(value) as GenerationDocuments[K];
  }
}
