import { createHash } from 'node:crypto';
import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import { checkContractJson, decodeContractJson } from './contractJson.js';
import { freezeLifecycle } from './lifecycleCodec.js';
import { frozenSchemas } from './frozenContracts.generated.js';
import { workspaceValidationSchema } from './workspaceValidationContracts.generated.js';
import type { UnittestScope, WorkspaceValidationRecord } from '../../shared/workspaceValidation.js';

export const WORKSPACE_VALIDATION_CAPABILITY = 'workspace-validation.v1';
export const VALIDATION_MAX_REQUEST_BYTES = 1048576;
export const VALIDATION_MAX_RESPONSE_BYTES = VALIDATION_MAX_REQUEST_BYTES + 8192;
export class WorkspaceValidationError extends Error {
  constructor(readonly code: string) { super(code); this.name = 'WorkspaceValidationError'; }
}
export interface ValidationSettingsResult {
  readonly contract_version: 'workspace-validation.v1'; readonly instance_id: string; readonly workspace_id: string;
  readonly record: WorkspaceValidationRecord | null;
}
interface Documents {
  GetRequest: { readonly instance_id: string; readonly workspace_id: string };
  ConfigureRequest: { readonly instance_id: string; readonly workspace_id: string; readonly expected_version: number | null;
    readonly idempotency_key: string; readonly scopes: readonly UnittestScope[] };
  SettingsResult: ValidationSettingsResult;
  Error: { readonly error_code: string };
}
type Kind = keyof Documents;
let validators: ReadonlyMap<Kind, ValidateFunction> | undefined;
function compiled(): ReadonlyMap<Kind, ValidateFunction> {
  if (validators) return validators;
  const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, coerceTypes: false, useDefaults: false, removeAdditional: false });
  addFormats.default(ajv);
  for (const schema of frozenSchemas) ajv.addSchema(schema);
  ajv.addSchema(workspaceValidationSchema);
  const kinds: readonly Kind[] = ['GetRequest', 'ConfigureRequest', 'SettingsResult', 'Error'];
  return validators = new Map(kinds.map((kind) => [kind, ajv.compile({ $ref: `${workspaceValidationSchema.$id}#/$defs/${kind}` })]));
}
function limit(kind: Kind): number { return kind === 'SettingsResult' || kind === 'Error' ? VALIDATION_MAX_RESPONSE_BYTES : VALIDATION_MAX_REQUEST_BYTES; }
export function canonicalValidation(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonicalValidation).join(',')}]`;
  if (value !== null && typeof value === 'object') return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${canonicalValidation((value as Record<string, unknown>)[key])}`).join(',')}}`;
  return JSON.stringify(value);
}
export class WorkspaceValidationCodec {
  encode<K extends Kind>(kind: K, input: unknown): Buffer {
    this.validate(kind, input);
    const bytes = Buffer.from(JSON.stringify(input), 'utf8');
    if (bytes.byteLength > limit(kind)) throw new WorkspaceValidationError('VALIDATION_LIMIT_EXCEEDED');
    return bytes;
  }
  decode<K extends Kind>(kind: K, bytes: Uint8Array): Documents[K] {
    if (bytes.byteLength > limit(kind)) throw new WorkspaceValidationError('VALIDATION_LIMIT_EXCEEDED');
    try {
      const value = decodeContractJson(new TextDecoder('utf-8', { fatal: true }).decode(bytes), {
        integerNumbersOnly: true, limits: { maxBytes: limit(kind), maxDepth: 16, maxNodes: 50000 } });
      this.validate(kind, value); return freezeLifecycle(value as Documents[K]);
    } catch (error) { if (error instanceof WorkspaceValidationError) throw error; throw new WorkspaceValidationError('VALIDATION_INVALID_DOCUMENT'); }
  }
  private validate(kind: Kind, value: unknown): void {
    try {
      checkContractJson(value, { maxBytes: limit(kind), maxDepth: 16, maxNodes: 50000 });
      if (!compiled().get(kind)?.(value)) throw new Error();
      const record = kind === 'SettingsResult' ? (value as ValidationSettingsResult).record : null;
      const scopes = record?.scopes ?? (kind === 'ConfigureRequest' ? (value as Documents['ConfigureRequest']).scopes : undefined);
      if (scopes && new Set(scopes.map((item) => item.selection.scope_id)).size !== scopes.length) throw new Error();
      if (record) {
        if (record.workspace_id !== (value as ValidationSettingsResult).workspace_id) throw new Error();
        const ids = record.scopes.map((item) => item.selection.scope_id);
        if (JSON.stringify(ids) !== JSON.stringify([...ids].sort())) throw new Error();
        const digest = createHash('sha256').update(canonicalValidation({ profile: 'devflow.workspace-validation-policy.v1', scopes: record.scopes })).digest('hex');
        if (digest !== record.sha256) throw new Error();
      }
    } catch { throw new WorkspaceValidationError('VALIDATION_INVALID_DOCUMENT'); }
  }
}
