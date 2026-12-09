import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import { checkContractJson, decodeContractJson } from './contractJson.js';
import { freezeLifecycle } from './lifecycleCodec.js';
import { localIndexSchema } from './localIndexContracts.generated.js';

export const LOCAL_INDEX_CAPABILITY = 'local-index.v1';
export const LOCAL_INDEX_MAX_REQUEST_BYTES = 16_384;
export const LOCAL_INDEX_MAX_RESPONSE_BYTES = 32_768;
export class LocalIndexError extends Error {
  constructor(readonly code: string) { super(code); this.name = 'LocalIndexError'; }
}
export interface LocalIndexStatusResult {
  readonly contract_version: 'local-index.v1';
  readonly instance_id: string;
  readonly status: {
    readonly enabled: boolean;
    readonly model_ready: boolean;
    readonly model_error_code: string | null;
    readonly configuration_revision: number;
    readonly model_profile_sha256: string | null;
    readonly model_selected: boolean;
    readonly settings_revision: number;
    readonly provisioning: {
      readonly enabled_by_default: false; readonly download_required_if_missing: true;
      readonly download_requires_confirmation: true; readonly download_size_bytes: number;
      readonly model: string; readonly repository: string; readonly revision: string;
      readonly weight_file: 'model_optimized.onnx'; readonly required_files: readonly string[];
      readonly accepted_paths: readonly ['model_directory', 'weight_file']; readonly runtime_network: false;
    };
    readonly download: {
      readonly phase: 'idle' | 'starting' | 'downloading' | 'verifying' | 'ready' | 'cancelled' | 'failed';
      readonly file: string | null; readonly received_bytes: number;
      readonly total_bytes: number; readonly error_code: string | null;
    };
  };
}
interface Documents {
  StatusRequest: { readonly instance_id: string };
  SetEnabledRequest: { readonly instance_id: string; readonly enabled: boolean; readonly expected_settings_revision: number };
  SelectModelRequest: { readonly instance_id: string; readonly native_selected_path: string; readonly expected_settings_revision: number };
  StatusResult: LocalIndexStatusResult;
  Error: { readonly error_code: string };
}
type Kind = keyof Documents;
let validators: ReadonlyMap<Kind, ValidateFunction> | undefined;
function compiled(): ReadonlyMap<Kind, ValidateFunction> {
  if (validators) return validators;
  const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, coerceTypes: false,
    useDefaults: false, removeAdditional: false });
  ajv.addSchema(localIndexSchema);
  const kinds: readonly Kind[] = ['StatusRequest', 'SetEnabledRequest', 'SelectModelRequest', 'StatusResult', 'Error'];
  return validators = new Map(kinds.map((kind) => [kind, ajv.compile({ $ref: `${localIndexSchema.$id}#/$defs/${kind}` })]));
}
function limit(kind: Kind): number {
  return kind === 'StatusResult' || kind === 'Error' ? LOCAL_INDEX_MAX_RESPONSE_BYTES : LOCAL_INDEX_MAX_REQUEST_BYTES;
}
export class LocalIndexCodec {
  encode<K extends Kind>(kind: K, input: unknown): Buffer {
    this.validate(kind, input);
    const bytes = Buffer.from(JSON.stringify(input), 'utf8');
    if (bytes.byteLength > limit(kind)) throw new LocalIndexError('INDEX_LIMIT_EXCEEDED');
    return bytes;
  }
  decode<K extends Kind>(kind: K, bytes: Uint8Array): Documents[K] {
    if (bytes.byteLength > limit(kind)) throw new LocalIndexError('INDEX_LIMIT_EXCEEDED');
    try {
      const value = decodeContractJson(new TextDecoder('utf-8', { fatal: true }).decode(bytes), { integerNumbersOnly: true,
        limits: { maxBytes: limit(kind), maxDepth: 16, maxNodes: 2048 } });
      this.validate(kind, value);
      return freezeLifecycle(value as Documents[K]);
    } catch (error) {
      if (error instanceof LocalIndexError) throw error;
      throw new LocalIndexError('INDEX_INVALID_DOCUMENT');
    }
  }
  private validate(kind: Kind, value: unknown): void {
    try {
      checkContractJson(value, { maxBytes: limit(kind), maxDepth: 16, maxNodes: 2048 });
      if (!compiled().get(kind)?.(value)) throw new Error();
      if (kind === 'StatusResult') {
        const { status } = value as LocalIndexStatusResult;
        if (status.download.received_bytes > status.download.total_bytes || status.model_ready && !status.enabled) throw new Error();
      }
    } catch { throw new LocalIndexError('INDEX_INVALID_DOCUMENT'); }
  }
}
