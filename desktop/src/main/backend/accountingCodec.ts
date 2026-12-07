import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import { visit } from 'jsonc-parser';
import type { AccountingDocuments, AccountingEvent, AccountingKind, RunAccounting } from '../../shared/accountingDocuments.js';
export type * from '../../shared/accountingDocuments.js';
import { accountingEventsSchema, accountingSchema } from './accountingContracts.generated.js';
import { checkContractJson, decodeContractJson } from './contractJson.js';
import { frozenSchemas } from './frozenContracts.generated.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';

export const ACCOUNTING_MAX_DOCUMENT_BYTES = 16_384;
export const ACCOUNTING_MAX_EVENT_BYTES = 32_768;

export class AccountingError extends Error {
  constructor(readonly code = 'ACCOUNTING_INVALID_DOCUMENT') { super(code); this.name = 'AccountingError'; }
}

const kinds: readonly AccountingKind[] = ['RunAccounting', 'AccountingEvent'];
let validators: ReadonlyMap<AccountingKind, ValidateFunction> | undefined;
function compiled(): ReadonlyMap<AccountingKind, ValidateFunction> {
  if (validators) return validators;
  const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, validateFormats: true,
    coerceTypes: false, useDefaults: false, removeAdditional: false, loopRequired: 32, loopEnum: 32 });
  addFormats.default(ajv);
  for (const schema of frozenSchemas) ajv.addSchema(schema);
  ajv.addSchema(accountingSchema);
  ajv.addSchema(accountingEventsSchema);
  validators = new Map(kinds.map((kind) => [kind, ajv.compile({
    $ref: `${kind === 'RunAccounting' ? accountingSchema.$id : accountingEventsSchema.$id}#/$defs/${kind}`,
  })]));
  return validators;
}

function limit(kind: AccountingKind): number {
  if (!kinds.includes(kind)) throw new AccountingError();
  return kind === 'RunAccounting' ? ACCOUNTING_MAX_DOCUMENT_BYTES : ACCOUNTING_MAX_EVENT_BYTES;
}
function accountingFacts(value: RunAccounting): void {
  if ([value.limits.max_loops, value.reserved.tokens, value.consumed.logical_steps,
    value.consumed.model_attempts, value.consumed.tokens, value.consumed.graph_steps].some((number) => !Number.isSafeInteger(number))
    || value.consumed.logical_steps > value.limits.max_loops) throw new Error();
}

// Python distinguishes 1 from 1.0 in counters. Only the two seconds fields allow fractional/exponent syntax.
function wireNumbers(kind: AccountingKind, text: string): void {
  visit(text, { onLiteralValue(value, offset, length, _line, _character, pathSupplier) {
    if (typeof value !== 'number') return;
    const path = pathSupplier(), start = kind === 'AccountingEvent' ? 1 : 0;
    const seconds = path.length === start + 2 && (start === 0 || path[0] === 'payload')
      && (path[start] === 'consumed' || path[start] === 'reserved') && path[start + 1] === 'active_seconds';
    if (!seconds && !/^-?(0|[1-9]\d*)$/.test(text.slice(offset, offset + length))) throw new Error();
  } });
}

/** Pure document validation. It neither negotiates observation nor changes the frozen v2 event reader. */
export class AccountingCodec {
  readonly #validators = compiled();

  validate<K extends AccountingKind>(kind: K, value: unknown): void {
    try {
      const maximum = limit(kind);
      checkContractJson(value, { maxBytes: maximum, maxNodes: 10_000, maxDepth: 16 });
      if (!this.#validators.get(kind)?.(value)) throw new Error();
      if (kind === 'AccountingEvent') {
        const event = value as AccountingEvent;
        if (![event.schema_version, event.seq, event.run_version].every(Number.isSafeInteger)
          || event.run_id !== event.payload.run_id) throw new Error();
        accountingFacts(event.payload);
        if (Buffer.byteLength(canonicalLifecycleJson(event.payload), 'utf8') > ACCOUNTING_MAX_DOCUMENT_BYTES) throw new Error();
      } else accountingFacts(value as RunAccounting);
      if (Buffer.byteLength(canonicalLifecycleJson(value), 'utf8') > maximum) throw new Error();
    } catch { throw new AccountingError(); }
  }

  encode<K extends AccountingKind>(kind: K, value: unknown): Buffer {
    this.validate(kind, value);
    return Buffer.from(canonicalLifecycleJson(value), 'utf8');
  }

  decode<K extends AccountingKind>(kind: K, bytes: Uint8Array): AccountingDocuments[K] {
    try {
      const maximum = limit(kind);
      if (!(bytes instanceof Uint8Array) || bytes.byteLength === 0 || bytes.byteLength > maximum) throw new Error();
      const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
      const value = decodeContractJson(text, { limits: { maxBytes: maximum, maxNodes: 10_000, maxDepth: 16 } });
      this.validate(kind, value);
      wireNumbers(kind, text);
      return freezeLifecycle(value) as AccountingDocuments[K];
    } catch { throw new AccountingError(); }
  }
}
