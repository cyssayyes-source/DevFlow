import { Ajv2020 } from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import { visit } from 'jsonc-parser';
import type { ApprovalDisplay } from '../../shared/approvalDisplay.js';
import { BackendContractError, checkContractJson, decodeContractJson, type ContractJsonLimits } from './contractJson.js';
import { frozenSchemas } from './frozenContracts.generated.js';
import { approvalDisplaySchema } from './approvalDisplayContracts.generated.js';
export type { ApprovalDisplay } from '../../shared/approvalDisplay.js';

export const APPROVAL_DISPLAY_MAX_BYTES = 8 * 1024 * 1024;
const MAX_NODES = 65536;
const LIMITS: ContractJsonLimits = Object.freeze({ maxBytes: APPROVAL_DISPLAY_MAX_BYTES, maxNodes: 1_000_000, maxDepth: 64 });
const ajv = new Ajv2020({ strict: false, allErrors: false, ownProperties: true, validateFormats: true,
  coerceTypes: false, useDefaults: false, removeAdditional: false, loopRequired: 32, loopEnum: 32 });
addFormats.default(ajv);
for (const schema of frozenSchemas) ajv.addSchema(schema);
ajv.addSchema(approvalDisplaySchema);
const schemaCheck = ajv.compile({ $ref: `${approvalDisplaySchema.$id}#/$defs/ApprovalDisplay` });

function invalid(): never { throw new BackendContractError('APPROVAL_DISPLAY_INVALID'); }

/** Complete structural proof only; this never reconstructs executable arguments. */
export function validateApprovalDisplay(value: unknown): asserts value is ApprovalDisplay {
  checkContractJson(value, LIMITS);
  if (!schemaCheck(value)) invalid();
  const document = value as ApprovalDisplay;
  const nodes = new Set<string>();
  const containers = new Map(document.containers.map((container) => [container.path, container]));
  const children = new Map(document.containers.map((container) => [container.path, new Set<string>()]));
  for (const item of [...document.containers, ...document.fields]) {
    if (nodes.has(item.path) || (item.path !== '' && !item.path.startsWith('/')) || item.path.split('/').length - 1 > 64) invalid();
    if ('size' in item && !Number.isSafeInteger(item.size)) invalid();
    nodes.add(item.path);
  }
  if (!nodes.size || nodes.size > MAX_NODES || !nodes.has('')) invalid();
  if (containers.get('')?.type !== 'object' && !document.fields.some((field) => field.path === '' && field.value.type === 'redacted')) invalid();
  for (const path of nodes) {
    if (!path) continue;
    const separator = path.lastIndexOf('/');
    const names = children.get(path.slice(0, separator));
    if (!names) invalid();
    names.add(path.slice(separator + 1));
  }
  for (const [path, container] of containers) {
    const names = children.get(path)!;
    if (names.size !== container.size) invalid();
    if (container.type === 'array') {
      for (let index = 0; index < names.size; index += 1) if (!names.has(String(index))) invalid();
    }
  }
}

export function decodeApprovalDisplay(content: Uint8Array): ApprovalDisplay {
  if (!(content instanceof Uint8Array) || content.byteLength > APPROVAL_DISPLAY_MAX_BYTES) invalid();
  let text: string;
  try { text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(content); }
  catch { invalid(); }
  const value = decodeContractJson(text, { limits: LIMITS });
  // JSON.parse erases 1.0 versus 1. Container counts must retain Python's exact-int boundary.
  visit(text, { onLiteralValue: (literal: unknown, offset, length, _line, _column, path) => {
    const location = path();
    if (location.length === 3 && location[0] === 'containers' && location[2] === 'size'
      && typeof literal === 'number' && !/^-?(0|[1-9]\d*)$/.test(text.slice(offset, offset + length))) invalid();
  } }, { allowTrailingComma: false, disallowComments: true, allowEmptyContent: false });
  validateApprovalDisplay(value);
  return value;
}

export function verifyApprovalDisplay(document: unknown, expected: {
  readonly argumentsHash: string; readonly redactionPolicyVersion: string;
}): asserts document is ApprovalDisplay {
  validateApprovalDisplay(document);
  if (document.arguments_hash !== expected.argumentsHash || document.redaction_policy_version !== expected.redactionPolicyVersion) {
    throw new BackendContractError('APPROVAL_DISPLAY_BINDING_MISMATCH');
  }
}
