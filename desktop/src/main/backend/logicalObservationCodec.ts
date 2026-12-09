import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import { visit } from 'jsonc-parser';
import type { RunSnapshotView } from '../../shared/runProjection.js';
import type { AccountingEvent } from '../../shared/accountingDocuments.js';
import { AccountingCodec } from './accountingCodec.js';
import { accountingEventsSchema, accountingSchema } from './accountingContracts.generated.js';
import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { BackendContractError, checkContractJson, decodeContractJson } from './contractJson.js';
import { validateQuestionFacts, validateResponseFacts, validateSnapshotFacts, type QuestionFacts } from './contractSemantics.js';
import { frozenSchemas } from './frozenContracts.generated.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';
import { logicalObservationSchema, logicalObservationV2Schema, catalogApprovalSchema, catalogToolsSchema } from './logicalObservationContracts.generated.js';
import type { BackendContractCodec, BackendOperation, BackendRequest, RunStreamRequest } from './httpTransport.js';
import type { SseFrame } from './sse.js';

export const LOGICAL_OBSERVATION_CAPABILITY = 'logical-observation.v1';
export const LOGICAL_OBSERVATION_V2_CAPABILITY = 'logical-observation.v2';
export type LogicalObservationProtocol = typeof LOGICAL_OBSERVATION_CAPABILITY | typeof LOGICAL_OBSERVATION_V2_CAPABILITY;
export const LOGICAL_SNAPSHOT_MAX_BYTES = 4 * 1024 * 1024;
export const LOGICAL_EVENT_MAX_BYTES = 256 * 1024 - 6;
type LogicalSnapshot = Extract<RunSnapshotView, { readonly contract_version: LogicalObservationProtocol }>;
let validators: { snapshot: ValidateFunction; snapshotV2: ValidateFunction; approval: ValidateFunction; event: ValidateFunction; question: ValidateFunction } | undefined;
function compiled() {
  if (validators) return validators;
  const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, validateFormats: true,
    coerceTypes: false, useDefaults: false, removeAdditional: false, loopRequired: 32, loopEnum: 32 });
  addFormats.default(ajv);
  for (const schema of frozenSchemas) ajv.addSchema(schema);
  ajv.addSchema(accountingSchema);
  ajv.addSchema(accountingEventsSchema);
  ajv.addSchema(logicalObservationSchema);
  ajv.addSchema(catalogToolsSchema);
  ajv.addSchema(catalogApprovalSchema);
  ajv.addSchema(logicalObservationV2Schema);
  validators = {
    snapshot: ajv.compile({ $ref: `${logicalObservationSchema.$id}#/$defs/RunSnapshot` }),
    snapshotV2: ajv.compile({ $ref: `${logicalObservationV2Schema.$id}#/$defs/RunSnapshot` }),
    approval: ajv.compile({ $ref: `${logicalObservationV2Schema.$id}#/$defs/ApprovalResponse` }),
    event: ajv.compile({ $ref: `${logicalObservationSchema.$id}#/$defs/RunEvent` }),
    question: ajv.compile({ $ref: 'https://schemas.devflow.invalid/v1/question.schema.json#/$defs/QuestionRequest' }),
  };
  return validators;
}

function toolIdentityMatches(tool: { tool_name: string; tool_version: number }, review: { tool_name: string; tool_version: number }): boolean {
  if (tool.tool_name === review.tool_name && tool.tool_version === review.tool_version) return true;
  if (['native.apply_patch', 'native.execute_process'].includes(tool.tool_name)) {
    return review.tool_name === tool.tool_name.slice(7) && review.tool_version === 1;
  }
  return ['native.write_file', 'native.edit_file'].includes(tool.tool_name)
    && review.tool_name === tool.tool_name.slice(7) && review.tool_version === tool.tool_version;
}

/** Separate snapshot/mixed-event codec. Shared resource pages and errors retain frozen v2 semantics. */
export class LogicalObservationCodec implements BackendContractCodec {
  readonly #validators = compiled();
  readonly #legacy = new FrozenV2BackendContractCodec();
  readonly #accounting = new AccountingCodec();

  constructor(readonly protocol: LogicalObservationProtocol = LOGICAL_OBSERVATION_CAPABILITY) {
    if (![LOGICAL_OBSERVATION_CAPABILITY, LOGICAL_OBSERVATION_V2_CAPABILITY].includes(protocol)) throw new TypeError('Invalid logical observation protocol');
  }

  decodeJson(text: string): unknown {
    const value = decodeContractJson(text);
    // Preserve exact integer spelling within the accounting subtree and mixed envelope.
    const root = value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null;
    const prefix = [LOGICAL_OBSERVATION_CAPABILITY, LOGICAL_OBSERVATION_V2_CAPABILITY].includes(String(root?.contract_version)) ? 'accounting'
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
    if (this.protocol === LOGICAL_OBSERVATION_V2_CAPABILITY) visit(text, { onLiteralValue(number, offset, length, _line, _column, getPath) {
      const path = getPath(), field = String(path.at(-1));
      const approval = path[0] === 'approval' && (path.length === 2 && ['approval_revision', 'version', 'context_revision', 'based_input_seq'].includes(field)
        || path.length === 3 && path[1] === 'review' && field === 'tool_version');
      const tool = path[0] === 'tools' && path.length === 3 && ['tool_version', 'context_revision', 'based_input_seq'].includes(field);
      if (typeof number === 'number' && (approval || tool) && !/^-?(0|[1-9]\d*)$/.test(text.slice(offset, offset + length))) throw new BackendContractError();
    } });
    return value;
  }

  validateRequest(request: BackendRequest | RunStreamRequest): void { this.#legacy.validateRequest(request); }

  validateResponse(operation: BackendOperation, status: number, value: unknown): void {
    if (operation === 'decideApproval' && status === 202 && this.protocol === LOGICAL_OBSERVATION_V2_CAPABILITY) {
      checkContractJson(value);
      if (!this.#validators.approval(value)) throw new BackendContractError();
      validateResponseFacts(operation, value, validateQuestionFacts);
      if (Buffer.byteLength(canonicalLifecycleJson(value), 'utf8') > LOGICAL_SNAPSHOT_MAX_BYTES) throw new BackendContractError();
      return;
    }
    if (operation !== 'getRun' || status !== 200) { this.#legacy.validateResponse(operation, status, value); return; }
    checkContractJson(value);
    const v2 = this.protocol === LOGICAL_OBSERVATION_V2_CAPABILITY;
    if (!(v2 ? this.#validators.snapshotV2 : this.#validators.snapshot)(value)) throw new BackendContractError();
    const snapshot = value as LogicalSnapshot;
    if (v2 && new Set(snapshot.tools.map((tool) => tool.call_id)).size !== snapshot.tools.length) throw new BackendContractError();
    if (v2 && snapshot.approval) {
      const approval = snapshot.approval as typeof snapshot.approval & { readonly context_revision: number; readonly based_input_seq: number };
      if (snapshot.tools.some((tool) => tool.call_id === approval.call_id
        && (tool.context_revision !== approval.context_revision || tool.based_input_seq !== approval.based_input_seq))) throw new BackendContractError();
    }
    validateSnapshotFacts(snapshot, (question: QuestionFacts) => {
      if (!this.#validators.question(question)) throw new BackendContractError();
      validateQuestionFacts(question);
    }, v2 ? toolIdentityMatches : undefined);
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
