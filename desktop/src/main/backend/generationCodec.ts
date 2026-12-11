import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import type { GenerationDocuments, GenerationKind, GenerationStatus, PreparedGeneration } from '../../shared/generationDocuments.js';
import type { LogicalGenerationDocuments, LogicalPreparedGeneration } from '../../shared/logicalGenerationDocuments.js';
export type * from '../../shared/generationDocuments.js';
export type * from '../../shared/logicalGenerationDocuments.js';
import { checkContractJson, decodeContractJson } from './contractJson.js';
import { frozenSchemas } from './frozenContracts.generated.js';
import { generationDependencySchemas, generationSchema } from './generationContracts.generated.js';
import { automaticHistoryGenerationSchema, logicalGenerationSchema } from './logicalGenerationContracts.generated.js';
import { automaticHistoryRunSchema, logicalRunSchema } from './logicalRunContracts.generated.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';

export const GENERATION_CAPABILITY = 'desktop-generation.v1';
export const LOGICAL_GENERATION_CAPABILITY = 'desktop-generation.v2';
export const AUTOMATIC_HISTORY_CAPABILITY = 'desktop-generation.v3';
export const GENERATION_MAX_REQUEST_BYTES = 16_384;
export const GENERATION_MAX_RESPONSE_BYTES = 262_144;


export class GenerationError extends Error {
  constructor(readonly code: string) { super(code); this.name = 'GenerationError'; }
}

const kinds: readonly GenerationKind[] = ['IntentReference', 'PrepareRequest', 'PreparedGeneration', 'ConfirmRequest',
  'ResolveRequest', 'RevokeRequest', 'GenerationStatus', 'Error'];
type Protocol = typeof GENERATION_CAPABILITY | typeof LOGICAL_GENERATION_CAPABILITY | typeof AUTOMATIC_HISTORY_CAPABILITY;
type DocumentMap = { readonly [K in GenerationKind]: GenerationDocuments[K] | LogicalGenerationDocuments[K] };
const validators = new Map<Protocol, ReadonlyMap<GenerationKind, ValidateFunction>>();
function compiled(protocol: Protocol): ReadonlyMap<GenerationKind, ValidateFunction> {
  const cached = validators.get(protocol);
  if (cached) return cached;
  const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, validateFormats: true,
    coerceTypes: false, useDefaults: false, removeAdditional: false, loopRequired: 32, loopEnum: 32 });
  addFormats.default(ajv);
  for (const schema of frozenSchemas) ajv.addSchema(schema);
  for (const schema of generationDependencySchemas) ajv.addSchema(schema);
  ajv.addSchema(generationSchema);
  if (protocol !== GENERATION_CAPABILITY) {
    ajv.addSchema(logicalRunSchema);
    ajv.addSchema(logicalGenerationSchema);
    if (protocol === AUTOMATIC_HISTORY_CAPABILITY) {
      ajv.addSchema(automaticHistoryRunSchema);
      ajv.addSchema(automaticHistoryGenerationSchema);
    }
  }
  const schema = protocol === AUTOMATIC_HISTORY_CAPABILITY ? automaticHistoryGenerationSchema
    : protocol === LOGICAL_GENERATION_CAPABILITY ? logicalGenerationSchema : generationSchema;
  const result = new Map(kinds.filter((kind) => Object.hasOwn(schema.$defs, kind))
    .map((kind) => [kind, ajv.compile({ $ref: `${schema.$id}#/$defs/${kind}` })]));
  validators.set(protocol, result);
  return result;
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
class GenerationDocumentCodec<Documents extends DocumentMap> {
  readonly #validators: ReadonlyMap<GenerationKind, ValidateFunction>;

  constructor(private readonly protocol: Protocol) { this.#validators = compiled(protocol); }

  validate<K extends GenerationKind>(kind: K, value: unknown): void {
    try {
      const maximum = limit(kind);
      checkContractJson(value, { maxBytes: maximum, maxNodes: 100_000, maxDepth: 64 });
      const automaticHistory = this.protocol === LOGICAL_GENERATION_CAPABILITY
        && (kind === 'PrepareRequest' || kind === 'PreparedGeneration')
        && (value as { readonly contract_version?: string } | null)?.contract_version === AUTOMATIC_HISTORY_CAPABILITY;
      const validators = automaticHistory ? compiled(AUTOMATIC_HISTORY_CAPABILITY) : this.#validators;
      if (!validators.get(kind)?.(value)) throw new Error();
      exactNumbers(value);
      if (kind === 'GenerationStatus') statusFacts(value as GenerationStatus);
      if (kind === 'PreparedGeneration') {
        const prepared = value as PreparedGeneration | LogicalPreparedGeneration;
        statusFacts(prepared.status);
        const binding = prepared.provider_binding, profile = prepared.model_profile, selection = prepared.request.model;
        if (binding.provider_id !== profile.provider_id || binding.api_profile !== profile.api_profile
          || binding.config_version !== profile.config_version || selection.provider_id !== profile.provider_id
          || selection.api_profile !== profile.api_profile || selection.model_id !== profile.model_id
          || (selection.configuration_ref !== undefined && selection.configuration_ref !== binding.config_id)
          || prepared.execution_mode !== prepared.request.execution_mode || prepared.instance_id !== prepared.status.instance_id
          || canonicalLifecycleJson(prepared.intent) !== canonicalLifecycleJson(prepared.status.intent)
          || (!automaticHistory && canonicalLifecycleJson(prepared.sources.map((source) => source.id))
            !== canonicalLifecycleJson(('source_message_ids' in prepared.request ? prepared.request.source_message_ids : undefined) ?? []))) throw new Error();
      }
      if (Buffer.byteLength(canonicalLifecycleJson(value), 'utf8') > maximum) throw new Error();
    } catch { throw new GenerationError('GENERATION_INVALID_DOCUMENT'); }
  }

  encode<K extends GenerationKind>(kind: K, value: unknown): Buffer {
    this.validate(kind, value);
    return Buffer.from(canonicalLifecycleJson(value), 'utf8');
  }

  decode<K extends GenerationKind>(kind: K, bytes: Uint8Array): Documents[K] {
    let value: unknown;
    try {
      const maximum = limit(kind);
      if (!(bytes instanceof Uint8Array) || bytes.byteLength > maximum) throw new Error();
      value = decodeContractJson(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes), {
        integerNumbersOnly: true, limits: { maxBytes: maximum, maxNodes: 100_000, maxDepth: 64 },
      });
    } catch { throw new GenerationError('GENERATION_INVALID_DOCUMENT'); }
    this.validate(kind, value);
    return freezeLifecycle(value) as Documents[K];
  }
}

export class GenerationCodec extends GenerationDocumentCodec<GenerationDocuments> {
  constructor() { super(GENERATION_CAPABILITY); }
}

export class LogicalGenerationCodec extends GenerationDocumentCodec<LogicalGenerationDocuments> {
  constructor() { super(LOGICAL_GENERATION_CAPABILITY); }
}
