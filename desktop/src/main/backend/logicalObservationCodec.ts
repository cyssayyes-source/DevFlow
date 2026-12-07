import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import { visit } from 'jsonc-parser';
import type { RunSnapshotView } from '../../shared/runProjection.js';
import type { AccountingEvent } from '../../shared/accountingDocuments.js';
import { AccountingCodec } from './accountingCodec.js';
import { accountingEventsSchema, accountingSchema } from './accountingContracts.generated.js';
import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { BackendContractError, checkContractJson, decodeContractJson } from './contractJson.js';
import { validateQuestionFacts, validateSnapshotFacts, type QuestionFacts } from './contractSemantics.js';
import { frozenSchemas } from './frozenContracts.generated.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';
import { logicalObservationSchema } from './logicalObservationContracts.generated.js';
import type { BackendContractCodec, BackendOperation, BackendRequest, RunStreamRequest } from './httpTransport.js';
import type { SseFrame } from './sse.js';

export const LOGICAL_OBSERVATION_CAPABILITY = 'logical-observation.v1';
export const LOGICAL_SNAPSHOT_MAX_BYTES = 4 * 1024 * 1024;
export const LOGICAL_EVENT_MAX_BYTES = 256 * 1024 - 6;
type LogicalSnapshot = Extract<RunSnapshotView, { readonly contract_version: 'logical-observation.v1' }>;
let validators: { snapshot: ValidateFunction; event: ValidateFunction; question: ValidateFunction } | undefined;
function compiled() {
  if (validators) return validators;
  const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, validateFormats: true,
    coerceTypes: false, useDefaults: false, removeAdditional: false, loopRequired: 32, loopEnum: 32 });
  addFormats.default(ajv);
  for (const schema of frozenSchemas) ajv.addSchema(schema);
  ajv.addSchema(accountingSchema);
  ajv.addSchema(accountingEventsSchema);
  ajv.addSchema(logicalObservationSchema);
  validators = {
    snapshot: ajv.compile({ $ref: `${logicalObservationSchema.$id}#/$defs/RunSnapshot` }),
    event: ajv.compile({ $ref: `${logicalObservationSchema.$id}#/$defs/RunEvent` }),
    question: ajv.compile({ $ref: 'https://schemas.devflow.invalid/v1/question.schema.json#/$defs/QuestionRequest' }),
  };
  return validators;
}

/** Separate snapshot/mixed-event codec. Shared resource pages and errors retain frozen v2 semantics. */
export class LogicalObservationCodec implements BackendContractCodec {
  readonly #validators = compiled();
  readonly #legacy = new FrozenV2BackendContractCodec();
  readonly #accounting = new AccountingCodec();

  decodeJson(text: string): unknown {
    const value = decodeContractJson(text);
    // Preserve exact integer spelling within the accounting subtree and mixed envelope.
    const root = value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null;
    const prefix = root?.contract_version === LOGICAL_OBSERVATION_CAPABILITY ? 'accounting'
      : root?.schema_version === 3 ? 'payload' : null;
    if (prefix) visit(text, { onLiteralValue(number, offset, length, _line, _column, getPath) {
      if (typeof number !== 'number') return;
      const path = getPath();
      const envelope = prefix === 'payload' && path.length === 1 && ['schema_version', 'seq', 'run_version'].includes(String(path[0]));
      if (path[0] !== prefix && !envelope) return;
      const seconds = path.length === 3 && ['consumed', 'reserved'].includes(String(path[1])) && path[2] === 'active_seconds';
      if (!seconds && !/^-?(0|[1-9]\d*)$/.test(text.slice(offset, offset + length))) throw new BackendContractError();
    } });
    if (root && 'schema_version' in root) visit(text, { onLiteralValue(number, offset, length, _line, _column, getPath) {
      const path = getPath();
      if (typeof number === 'number' && path.length === 1 && ['schema_version', 'seq', 'run_version'].includes(String(path[0]))
        && !/^-?(0|[1-9]\d*)$/.test(text.slice(offset, offset + length))) throw new BackendContractError();
    } });
    return value;
  }

  validateRequest(request: BackendRequest | RunStreamRequest): void { this.#legacy.validateRequest(request); }

  validateResponse(operation: BackendOperation, status: number, value: unknown): void {
    if (operation !== 'getRun' || status !== 200) { this.#legacy.validateResponse(operation, status, value); return; }
    checkContractJson(value);
    if (!this.#validators.snapshot(value)) throw new BackendContractError();
    const snapshot = value as LogicalSnapshot;
    validateSnapshotFacts(snapshot, (question: QuestionFacts) => {
      if (!this.#validators.question(question)) throw new BackendContractError();
      validateQuestionFacts(question);
    });
    this.#accounting.validate('RunAccounting', snapshot.accounting);
    if (snapshot.run.id !== snapshot.accounting.run_id) throw new BackendContractError('SSE_IDENTITY_MISMATCH');
    if (Buffer.byteLength(canonicalLifecycleJson(snapshot), 'utf8') > LOGICAL_SNAPSHOT_MAX_BYTES) throw new BackendContractError();
  }

  validateEvent(frame: SseFrame, value: unknown): void {
    checkContractJson(value);
    if (!this.#validators.event(value)) throw new BackendContractError();
    const event = value as AccountingEvent;
    if (![event.schema_version, event.seq, event.run_version].every(Number.isSafeInteger)
      || frame.id !== `${event.run_id}:${event.seq}` || frame.event !== event.type) throw new BackendContractError('SSE_IDENTITY_MISMATCH');
    if (event.schema_version === 3) this.#accounting.validate('AccountingEvent', value);
    else this.#legacy.validateEvent(frame, value);
    if (Buffer.byteLength(canonicalLifecycleJson(value), 'utf8') > LOGICAL_EVENT_MAX_BYTES) throw new BackendContractError();
  }

  decodeSnapshot(bytes: Uint8Array): LogicalSnapshot {
    const value = this.document(bytes, LOGICAL_SNAPSHOT_MAX_BYTES);
    this.validateResponse('getRun', 200, value);
    return freezeLifecycle(value) as LogicalSnapshot;
  }

  decodeEvent(bytes: Uint8Array): unknown {
    const value = this.document(bytes, LOGICAL_EVENT_MAX_BYTES);
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new BackendContractError();
    const event = value as AccountingEvent;
    this.validateEvent({ id: `${event.run_id}:${event.seq}`, event: event.type, data: '' }, value);
    return freezeLifecycle(value);
  }

  private document(bytes: Uint8Array, maximum: number): unknown {
    try {
      if (!(bytes instanceof Uint8Array) || !bytes.byteLength || bytes.byteLength > maximum) throw new Error();
      return this.decodeJson(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes));
    } catch { throw new BackendContractError(); }
  }
}
