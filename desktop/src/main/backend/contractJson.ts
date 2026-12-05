import { visit } from 'jsonc-parser';
import { isSafeNumber } from 'lossless-json';

const MAX_BYTES = 4 * 1024 * 1024;
const MAX_NODES = 100_000;
const MAX_DEPTH = 64;

export interface ContractJsonLimits {
  readonly maxBytes: number;
  readonly maxNodes: number;
  readonly maxDepth: number;
}
const DEFAULT_LIMITS: ContractJsonLimits = Object.freeze({ maxBytes: MAX_BYTES, maxNodes: MAX_NODES, maxDepth: MAX_DEPTH });
const CEILINGS: ContractJsonLimits = Object.freeze({ maxBytes: 8 * 1024 * 1024, maxNodes: 1_000_000, maxDepth: MAX_DEPTH });
function limitsFor(limits: ContractJsonLimits | undefined): ContractJsonLimits {
  if (limits === undefined) return DEFAULT_LIMITS;
  if (!limits || Object.keys(limits).length !== 3 || Object.keys(limits).some((key) => !Object.hasOwn(CEILINGS, key))
    || Object.entries(limits).some(([key, value]) => !Number.isSafeInteger(value) || value < 1
      || value > CEILINGS[key as keyof ContractJsonLimits])) throw new RangeError('Invalid trusted JSON limits');
  return limits;
}

export class BackendContractError extends Error {
  constructor(readonly code = 'SCHEMA_VALIDATION_FAILED') {
    super(code);
    this.name = 'BackendContractError';
  }
}

function reject(code: string): never { throw new BackendContractError(code); }

function scalarString(value: string): void {
  for (const scalar of value) {
    const code = scalar.codePointAt(0)!;
    if (code >= 0xd800 && code <= 0xdfff) reject('INVALID_JSON_SCALAR');
  }
}

function safeNumber(value: number): void {
  if (!Number.isFinite(value) || Math.abs(value) > Number.MAX_SAFE_INTEGER) reject('UNSAFE_JSON_NUMBER');
}

/** Validate decoded/IPC values without invoking accessors or accepting non-JSON objects. */
export function checkContractJson(value: unknown, limits?: ContractJsonLimits): void {
  const bounds = limitsFor(limits);
  let nodes = 0;
  let bytes = 0;
  const ancestors = new Set<object>();
  const walk = (item: unknown, depth: number): void => {
    nodes += 1;
    if (nodes > bounds.maxNodes || depth > bounds.maxDepth) reject('JSON_LIMIT_EXCEEDED');
    if (typeof item === 'string') {
      scalarString(item);
      bytes += Buffer.byteLength(JSON.stringify(item), 'utf8');
    } else if (typeof item === 'number') {
      safeNumber(item);
      bytes += String(item).length;
    } else if (item === null || typeof item === 'boolean') bytes += item === false ? 5 : 4;
    else if (typeof item === 'object') {
      if (ancestors.has(item)) reject('INVALID_JSON_DOCUMENT');
      const array = Array.isArray(item);
      const prototype = Object.getPrototypeOf(item);
      if (array ? prototype !== Array.prototype : prototype !== Object.prototype && prototype !== null) reject('INVALID_JSON_DOCUMENT');
      const keys = Reflect.ownKeys(item);
      if (keys.length > bounds.maxNodes || keys.some((key) => typeof key !== 'string')) reject('INVALID_JSON_DOCUMENT');
      const descriptors = Object.getOwnPropertyDescriptors(item);
      if (Object.values(descriptors).some((descriptor) => !('value' in descriptor))) reject('INVALID_JSON_DOCUMENT');
      ancestors.add(item);
      bytes += 2;
      if (array) {
        if (item.length > bounds.maxNodes || keys.length !== item.length + 1) reject('INVALID_JSON_DOCUMENT');
        for (let index = 0; index < item.length; index += 1) {
          const descriptor = descriptors[String(index)];
          if (!descriptor?.enumerable) reject('INVALID_JSON_DOCUMENT');
          walk(descriptor.value, depth + 1);
          if (index > 0) bytes += 1;
        }
      } else {
        let index = 0;
        for (const [key, descriptor] of Object.entries(descriptors)) {
          if (!descriptor.enumerable) reject('INVALID_JSON_DOCUMENT');
          walk(key, depth + 1);
          walk(descriptor.value, depth + 1);
          bytes += index++ > 0 ? 2 : 1;
        }
      }
      ancestors.delete(item);
    } else reject('INVALID_JSON_DOCUMENT');
    if (bytes > bounds.maxBytes) reject('JSON_LIMIT_EXCEEDED');
  };
  walk(value, 0);
}

/** jsonc-parser supplies lexical structure; all JSONC extensions are explicitly disabled. */
export function decodeContractJson(text: string, options: { integerNumbersOnly?: boolean; limits?: ContractJsonLimits } = {}): unknown {
  const bounds = limitsFor(options.limits);
  if (typeof text !== 'string') reject('INVALID_JSON_DOCUMENT');
  if (text.length > bounds.maxBytes || Buffer.byteLength(text, 'utf8') > bounds.maxBytes) reject('JSON_LIMIT_EXCEEDED');
  const scopes: (Set<string> | null)[] = [];
  let nodes = 0;
  const count = (): void => {
    nodes += 1;
    if (nodes > bounds.maxNodes || scopes.length > bounds.maxDepth) reject('JSON_LIMIT_EXCEEDED');
  };
  const begin = (scope: Set<string> | null): void => { count(); scopes.push(scope); };
  try {
    visit(text, {
      onObjectBegin: () => begin(new Set()),
      onArrayBegin: () => begin(null),
      onObjectEnd: () => { scopes.pop(); },
      onArrayEnd: () => { scopes.pop(); },
      onObjectProperty: (key) => {
        count();
        scalarString(key);
        const scope = scopes.at(-1);
        if (!scope || scope.has(key)) reject('DUPLICATE_JSON_KEY');
        scope.add(key);
      },
      onLiteralValue: (value: unknown, offset, length) => {
        count();
        if (typeof value === 'string') scalarString(value);
        if (typeof value === 'number') {
          safeNumber(value);
          const spelling = text.slice(offset, offset + length);
          if (options.integerNumbersOnly && !/^-?(0|[1-9]\d*)$/.test(spelling)) reject('INVALID_JSON_INTEGER');
          if (!isSafeNumber(spelling)) reject('UNSAFE_JSON_NUMBER');
        }
      },
      onError: () => reject('INVALID_JSON_DOCUMENT'),
    }, { allowTrailingComma: false, disallowComments: true, allowEmptyContent: false });
    const value: unknown = JSON.parse(text);
    checkContractJson(value, bounds);
    return value;
  } catch (error) {
    if (error instanceof BackendContractError) throw error;
    reject('INVALID_JSON_DOCUMENT');
  }
}
