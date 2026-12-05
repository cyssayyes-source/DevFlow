import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import { checkContractJson, decodeContractJson } from './contractJson.js';
import { lifecycleSchema } from './lifecycleContracts.generated.js';

export type LifecycleKind = 'Versions' | 'SupportedVersions' | 'Capabilities' | 'StartupRequest'
  | 'Listening' | 'Readiness' | 'ShutdownRequest' | 'ActiveRun' | 'DrainFacts'
  | 'ShutdownStatus' | 'ProjectionReadRequest' | 'ProjectionPage' | 'Error';

export interface ProtocolVersions { readonly api: number; readonly event: number; readonly hitl: number;
  readonly question: number; readonly tools: number; readonly graph: number }
export type SupportedVersions = { readonly [K in keyof ProtocolVersions]: readonly number[] };
export interface StartupRequest { readonly protocol_version: 1; readonly launch_id: string; readonly token: string;
  readonly supported_versions: SupportedVersions; readonly required_capabilities: readonly string[] }
export interface Listening { readonly protocol_version: 1; readonly launch_id: string; readonly instance_id: string;
  readonly host: '127.0.0.1' | '[::1]'; readonly port: number; readonly phase: 'listening';
  readonly versions: ProtocolVersions; readonly capabilities: readonly string[]; readonly compatible: boolean; readonly proof: string }
export interface Readiness { readonly protocol_version: 1; readonly instance_id: string;
  readonly phase: 'reconciling' | 'ready' | 'stopping'; readonly health: 'healthy' | 'storage_fault' | 'reconciling';
  readonly health_revision: number; readonly compatible: boolean; readonly admission_open: boolean; readonly reason_code: string | null }
export interface ShutdownRequest { readonly protocol_version: 1; readonly request_id: string; readonly action: 'cancel_and_exit' }
export interface DrainFacts { readonly graph_writers_stopped: boolean; readonly model_requests_stopped: boolean;
  readonly processes_stopped: boolean; readonly reservations_settled: boolean; readonly business_flushed: boolean;
  readonly checkpoint_flushed: boolean; readonly artifacts_flushed: boolean }
export interface ShutdownStatus { readonly protocol_version: 1; readonly instance_id: string; readonly request_id: string;
  readonly phase: 'draining' | 'safe_to_exit'; readonly safe_to_exit: boolean;
  readonly active_runs: readonly { readonly run_id: string; readonly status: string; readonly pause_status: string }[];
  readonly drain: DrainFacts; readonly evidence_refs: readonly string[] }
export interface ProjectionReadRequest { readonly run_id: string; readonly artifact_id: string; readonly sha256: string;
  readonly offset: number; readonly limit: number }
export interface ProjectionPage { readonly protocol_version: 1; readonly run_id: string; readonly artifact_id: string;
  readonly sha256: string; readonly classification: 'redacted_projection'; readonly size_bytes: number;
  readonly offset: number; readonly next_offset: number | null; readonly total_code_points: number;
  readonly text: string; readonly truncated: boolean; readonly projection_rule_version: number }
export interface LifecycleErrorDocument { readonly protocol_version: 1;
  readonly error_code: typeof lifecycleSchema.$defs.Error.properties.error_code.enum[number] }

export class LifecycleError extends Error {
  constructor(readonly code: string) { super(code); this.name = 'LifecycleError'; }
}

const kinds: readonly LifecycleKind[] = ['Versions', 'SupportedVersions', 'Capabilities', 'StartupRequest',
  'Listening', 'Readiness', 'ShutdownRequest', 'ActiveRun', 'DrainFacts', 'ShutdownStatus', 'ProjectionReadRequest', 'ProjectionPage', 'Error'];
let validators: ReadonlyMap<LifecycleKind, ValidateFunction> | undefined;
function compiled(): ReadonlyMap<LifecycleKind, ValidateFunction> {
  if (validators) return validators;
  const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, coerceTypes: false,
    useDefaults: false, removeAdditional: false });
  ajv.addSchema(lifecycleSchema);
  validators = new Map(kinds.map((kind) => [kind, ajv.compile({ $ref: `${lifecycleSchema.$id}#/$defs/${kind}` })]));
  return validators;
}

export function freezeLifecycle<T>(value: T): T {
  if (value && typeof value === 'object' && !Object.isFrozen(value)) {
    for (const item of Object.values(value)) freezeLifecycle(item);
    Object.freeze(value);
  }
  return value;
}

/** Offline schema validation plus the authoritative Python codec's cross-field invariants. */
export class DesktopLifecycleCodec {
  readonly #validators = compiled();

  validate(kind: LifecycleKind, value: unknown): void {
    try {
      checkContractJson(value);
      if (!this.#validators.get(kind)?.(value)) throw new Error();
      if (kind === 'Readiness') {
        const state = value as Readiness;
        const ready = state.phase === 'ready';
        if (state.admission_open !== ready || (ready && (state.health !== 'healthy' || !state.compatible
          || state.reason_code !== null)) || (!ready && state.reason_code === null)) throw new Error();
      } else if (kind === 'ShutdownStatus') {
        const state = value as ShutdownStatus;
        const safe = state.active_runs.length === 0 && Object.values(state.drain).every((fact) => fact === true)
          && state.evidence_refs.length > 0;
        if (new Set(state.active_runs.map((run) => run.run_id)).size !== state.active_runs.length
          || state.safe_to_exit !== safe || (state.phase === 'safe_to_exit') !== safe) throw new Error();
      } else if (kind === 'ProjectionPage') {
        const page = value as ProjectionPage;
        const end = page.offset + [...page.text].length;
        const incomplete = end < page.total_code_points;
        if (!Number.isSafeInteger(end) || end > page.total_code_points || page.truncated !== incomplete
          || page.next_offset !== (incomplete ? end : null) || (incomplete && !page.text)) throw new Error();
      }
    } catch { throw new LifecycleError('LIFECYCLE_INVALID_DOCUMENT'); }
  }

  decode(kind: LifecycleKind, bytes: Uint8Array): unknown {
    if (!(bytes instanceof Uint8Array) || bytes.byteLength > 4 * 1024 * 1024) throw new LifecycleError('LIFECYCLE_INVALID_DOCUMENT');
    let value: unknown;
    try { value = decodeContractJson(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes), { integerNumbersOnly: true }); }
    catch { throw new LifecycleError('LIFECYCLE_INVALID_DOCUMENT'); }
    this.validate(kind, value);
    return freezeLifecycle(value);
  }

  encode(kind: LifecycleKind, value: unknown): Buffer {
    this.validate(kind, value);
    const bytes = Buffer.from(canonicalLifecycleJson(value), 'utf8');
    if (bytes.length > 4 * 1024 * 1024) throw new LifecycleError('LIFECYCLE_INVALID_DOCUMENT');
    return bytes;
  }
}

/** Called only on schema-validated JSON; all schema field names use ASCII. */
export function canonicalLifecycleJson(value: unknown): string {
  const sort = (item: unknown): unknown => {
    if (Array.isArray(item)) return item.map(sort);
    if (item !== null && typeof item === 'object') {
      return Object.fromEntries(Object.entries(item).sort(([left], [right]) => left < right ? -1 : left > right ? 1 : 0)
        .map(([key, child]) => [key, sort(child)]));
    }
    return item;
  };
  return JSON.stringify(sort(value));
}
