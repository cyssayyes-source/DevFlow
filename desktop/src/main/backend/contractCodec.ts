import { Ajv2020, type ValidateFunction } from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import type { BackendContractCodec, BackendOperation, BackendRequest, RunStreamRequest } from './httpTransport.js';
import type { SseFrame } from './sse.js';
import { BackendContractError, checkContractJson, decodeContractJson } from './contractJson.js';
import { frozenOperations, frozenSchemas, type FrozenOperation } from './frozenContracts.generated.js';
import { validateBudgetFacts, validateEventFacts, validateQuestionFacts, validateResponseFacts, type QuestionFacts } from './contractSemantics.js';

export { BackendContractError } from './contractJson.js';

interface OperationValidators {
  readonly request: ValidateFunction;
  readonly responses: ReadonlyMap<string, ValidateFunction | 'stream' | 'none'>;
}

interface Validators {
  readonly operations: ReadonlyMap<string, OperationValidators>;
  readonly event: ValidateFunction;
  readonly question: ValidateFunction;
  readonly validateSchema: (schema: object) => boolean;
}

let compiled: Validators | undefined;

function requestSchema(identifier: string, operation: FrozenOperation): object {
  const properties: Record<string, object> = { operation: { const: identifier } };
  const required = ['operation'];
  const query: Record<string, object> = {};
  for (const parameter of operation.parameters) {
    if (parameter.location === 'path') {
      if (parameter.name !== 'id') throw new Error('Unsupported frozen path parameter');
      properties.id = parameter.schema;
      if (parameter.required) required.push('id');
    } else if (parameter.location === 'header') {
      if (parameter.name.toLowerCase() === 'idempotency-key') {
        properties.idempotencyKey = parameter.schema;
        if (parameter.required) required.push('idempotencyKey');
      } else if (!['x-devflow-hitl-version', 'last-event-id'].includes(parameter.name.toLowerCase())) {
        throw new Error('Unsupported frozen header');
      }
    } else if (parameter.location === 'query') {
      if (identifier === 'streamRunEvents') {
        if (parameter.name !== 'after_seq') throw new Error('Unsupported frozen stream cursor');
        properties.afterSequence = parameter.schema;
        required.push('afterSequence');
      } else query[parameter.name] = parameter.schema;
    } else throw new Error('Unsupported frozen parameter');
  }
  if (Object.keys(query).length) properties.query = { type: 'object', properties: query, additionalProperties: false };
  if (operation.body) { properties.body = operation.body; required.push('body'); }
  return { type: 'object', properties, required, additionalProperties: false };
}

function validators(): Validators {
  if (compiled) return compiled;
  // All references resolve from this local bundle. No loader or async schema compilation exists.
  // Frozen schemas use valid conditional schemas that do not satisfy AJV's optional strict lint.
  const ajv = new Ajv2020({
    strict: false, allErrors: false, ownProperties: true, validateFormats: true,
    coerceTypes: false, useDefaults: false, removeAdditional: false,
    loopRequired: 32, loopEnum: 32,
  });
  addFormats.default(ajv);
  for (const schema of frozenSchemas) ajv.addSchema(schema);
  const operations = new Map<string, OperationValidators>();
  for (const [identifier, operation] of Object.entries(frozenOperations)) {
    const responses = new Map<string, ValidateFunction | 'stream' | 'none'>();
    for (const [status, response] of Object.entries(operation.responses)) {
      responses.set(status, response.media === 'text/event-stream' ? 'stream'
        : response.schema ? ajv.compile(response.schema) : 'none');
    }
    operations.set(identifier, { request: ajv.compile(requestSchema(identifier, operation)), responses });
  }
  compiled = {
    operations,
    event: ajv.compile({ $ref: 'https://schemas.devflow.invalid/v2/events.schema.json' }),
    question: ajv.compile({ $ref: 'https://schemas.devflow.invalid/v1/question.schema.json#/$defs/QuestionRequest' }),
    validateSchema: (schema) => ajv.validateSchema(schema) === true,
  };
  return compiled;
}

function validate(check: ValidateFunction, value: unknown): void {
  if (!check(value)) throw new BackendContractError();
}

/** Complete frozen v2 wire validation. It grants no runtime permission or state transitions. */
export class FrozenV2BackendContractCodec implements BackendContractCodec {
  readonly #validators = validators();

  decodeJson(text: string): unknown { return decodeContractJson(text); }

  validateRequest(request: BackendRequest | RunStreamRequest): void {
    checkContractJson(request);
    if (!request || typeof request !== 'object') throw new BackendContractError();
    const operation = this.operation(request.operation);
    validate(operation.request, request);
    if (request.operation === 'createRun') validateBudgetFacts((request.body as { budget: unknown }).budget);
  }

  validateResponse(operation: BackendOperation, status: number, body: unknown): void {
    const contract = this.operation(operation);
    if (!Number.isInteger(status) || status < 100 || status > 599) throw new BackendContractError();
    const check = contract.responses.get(String(status)) ?? (status >= 400 ? contract.responses.get('default') : undefined);
    if (!check) throw new BackendContractError('UNDECLARED_HTTP_STATUS');
    if (check === 'stream') throw new BackendContractError('STREAM_VALIDATION_REQUIRED');
    checkContractJson(body);
    if (check === 'none') {
      if (body !== null) throw new BackendContractError();
      return;
    }
    validate(check, body);
    validateResponseFacts(operation, body, (question) => this.question(question));
  }

  validateEvent(frame: SseFrame, body: unknown): void {
    checkContractJson(body);
    validate(this.#validators.event, body);
    const event = body as { run_id: string; seq: number; type: string };
    if (!frame || frame.id !== `${event.run_id}:${event.seq}` || frame.event !== event.type) {
      throw new BackendContractError('SSE_IDENTITY_MISMATCH');
    }
    validateEventFacts(body, (question) => this.question(question));
  }

  private operation(identifier: string): OperationValidators {
    const operation = typeof identifier === 'string' ? this.#validators.operations.get(identifier) : undefined;
    if (!operation) throw new BackendContractError('UNKNOWN_OPERATION');
    return operation;
  }

  private question(question: QuestionFacts): void {
    validate(this.#validators.question, question);
    if (!this.#validators.validateSchema(question.response_schema)) throw new BackendContractError();
    validateQuestionFacts(question);
  }
}
