import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import type { CreateLogicalRunRequest } from '../../shared/logicalRunDocuments.js';
export type * from '../../shared/logicalRunDocuments.js';
import { checkContractJson, decodeContractJson } from './contractJson.js';
import { frozenSchemas } from './frozenContracts.generated.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';
import { logicalRunSchema } from './logicalRunContracts.generated.js';

export const LOGICAL_RUN_MAX_REQUEST_BYTES = 128 * 1024;
const limits = Object.freeze({ maxBytes: LOGICAL_RUN_MAX_REQUEST_BYTES, maxNodes: 10_000, maxDepth: 16 });

export class LogicalRunError extends Error {
  readonly code = 'LOGICAL_RUN_REQUEST_INVALID';
  constructor() { super('LOGICAL_RUN_REQUEST_INVALID'); this.name = 'LogicalRunError'; }
}

let validator: ValidateFunction | undefined;
function compiled(): ValidateFunction {
  if (validator) return validator;
  const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, validateFormats: true,
    coerceTypes: false, useDefaults: false, removeAdditional: false, loopRequired: 32, loopEnum: 32 });
  addFormats.default(ajv);
  for (const schema of frozenSchemas) ajv.addSchema(schema);
  ajv.addSchema(logicalRunSchema);
  return validator = ajv.compile({ $ref: `${logicalRunSchema.$id}#/$defs/CreateLogicalRunRequest` });
}

/** A request document is neither an execution grant nor a published HTTP operation. */
export class LogicalRunCodec {
  readonly #validator = compiled();

  validate(value: unknown): void {
    try {
      checkContractJson(value, limits);
      if (!this.#validator(value) || !Number.isSafeInteger((value as CreateLogicalRunRequest).execution_limits.max_loops)
        || Buffer.byteLength(canonicalLifecycleJson(value), 'utf8') > LOGICAL_RUN_MAX_REQUEST_BYTES) throw new Error();
    } catch { throw new LogicalRunError(); }
  }

  encode(value: unknown): Buffer {
    this.validate(value);
    return Buffer.from(canonicalLifecycleJson(value), 'utf8');
  }

  decode(bytes: Uint8Array): CreateLogicalRunRequest {
    try {
      if (!(bytes instanceof Uint8Array) || bytes.byteLength === 0 || bytes.byteLength > LOGICAL_RUN_MAX_REQUEST_BYTES) throw new Error();
      const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
      const value = decodeContractJson(text, { integerNumbersOnly: true, limits });
      this.validate(value);
      return freezeLifecycle(value) as CreateLogicalRunRequest;
    } catch { throw new LogicalRunError(); }
  }
}
