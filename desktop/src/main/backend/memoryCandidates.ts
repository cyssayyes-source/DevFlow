import { checkContractJson, decodeContractJson } from './contractJson.js';
import type { MemoryCandidateResult, MemoryCandidateView, MemoryDraft, MemoryReviewAction } from '../../shared/memoryCandidates.js';

export const MEMORY_CANDIDATES_CAPABILITY = 'memory-candidates.v1';
export const MEMORY_CANDIDATES_CHANNEL = 'memory-candidates:manage';

const id = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;
const actions = ['accept', 'replace', 'keep_both', 'keep_existing', 'forget_both', 'reject'] as const;
const limits = { maxBytes: 1024 * 1024, maxDepth: 10, maxNodes: 5000 };
const requestLimits = { ...limits, maxBytes: 72 * 1024 };
const errorCodes: Readonly<Record<number, readonly string[]>> = {
  401: ['AUTHENTICATION_REQUIRED'],
  404: ['MEMORY_NOT_AVAILABLE', 'NOT_FOUND'],
  409: ['MEMORY_CONFLICT', 'MEMORY_INSTANCE_CHANGED'],
  422: ['INVALID_REQUEST', 'MEMORY_INTENT_REQUIRED', 'SENSITIVE_MEMORY'],
  500: ['INTERNAL_ERROR'],
  503: ['SERVICE_UNAVAILABLE'],
};

function object(value: unknown): Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new Error('Invalid memory object');
  return value as Record<string, unknown>;
}

function text(value: unknown, max: number, empty = false): string {
  if (typeof value !== 'string' || [...value].length > max || (!empty && !value.trim())) throw new Error('Invalid memory text');
  return value;
}

function identifier(value: unknown): string {
  if (typeof value !== 'string' || !id.test(value)) throw new Error('Invalid memory identifier');
  return value;
}

function revision(value: unknown): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < 1) throw new Error('Invalid memory revision');
  return value;
}

function enumValue<T extends string>(value: unknown, values: readonly T[]): T {
  const found = values.find((item) => item === value);
  if (found === undefined) throw new Error('Invalid memory enum');
  return found;
}

function paths(value: unknown, min: number): readonly string[] {
  if (!Array.isArray(value) || value.length < min || value.length > 8) throw new Error('Invalid memory source paths');
  return value.map((path) => text(path, 240));
}

function draft(value: unknown, request = false): MemoryDraft {
  const item = object(value);
  if (request && Object.keys(item).some((key) => !['title', 'content', 'applies_when', 'keywords', 'expires_at'].includes(key))) {
    throw new Error('Unexpected memory draft field');
  }
  return {
    title: text(item.title, 256),
    content: text(item.content, 4096),
    applies_when: text(item.applies_when, 1024, true),
    ...(item.keywords === undefined ? {} : { keywords: text(item.keywords, 512, true) }),
    ...(item.expires_at == null ? {} : { expires_at: text(item.expires_at, 40) }),
  };
}

function workspace(value: unknown, expected: string): void {
  const scope = object(value);
  if (scope.type !== 'workspace' || scope.id !== expected) throw new Error('Memory scope mismatch');
}

function candidate(value: unknown, expected: string): MemoryCandidateView {
  const item = object(value);
  workspace(item.scope, expected);
  const source = object(item.source);
  const review = enumValue(item.review, ['add', 'duplicate', 'conflict', 'closed']);
  const details = item.details === null ? null : draft(item.details);
  let related: readonly [string, number] | null = null;
  if (item.related !== null) {
    if (!Array.isArray(item.related) || item.related.length !== 2) throw new Error('Invalid related memory');
    related = [identifier(item.related[0]), revision(item.related[1])];
  }
  if ((review === 'closed') !== (details === null) || (review === 'add' && related !== null)
    || ((review === 'duplicate' || review === 'conflict') && related === null)) throw new Error('Invalid memory review state');
  return {
    id: identifier(item.id), details, related, review, sourcePaths: paths(item.source_paths, 0),
    source: {
      runId: identifier(source.run_id),
      status: enumValue(source.run_status, ['succeeded', 'failed', 'cancelled']),
      validationStatus: enumValue(source.validation_status, ['not_run', 'passed', 'failed', 'inconclusive']),
      resultMessageId: identifier(source.result_message_id),
    },
  };
}

interface Transfer {
  readonly path: string;
  readonly body: Uint8Array;
  readonly write: boolean;
  decode(status: number, body: Uint8Array): MemoryCandidateResult;
}

export function memoryCandidateTransfer(input: unknown, instanceId: string): Transfer {
  checkContractJson(input, requestLimits);
  const item = object(input);
  const workspaceId = identifier(item.workspaceId);
  const operation = enumValue(item.operation, ['list', 'propose', 'review', 'get']);
  const write = operation === 'propose' || operation === 'review';
  const fields: readonly string[] = { list: [], propose: ['runId', 'sourcePaths', 'details'],
    review: ['candidateId', 'action', 'requestId', 'edited'], get: ['memoryId', 'revision'] }[operation];
  if (Object.keys(item).some((key) => key !== 'workspaceId' && key !== 'operation' && !fields.includes(key))) {
    throw new Error('Unexpected memory operation field');
  }
  const options: Record<string, unknown> = {};
  let action: MemoryReviewAction | undefined;
  if (operation === 'propose') Object.assign(options, {
    run_id: identifier(item.runId), details: draft(item.details, true), source_paths: paths(item.sourcePaths, 1),
  });
  if (operation === 'review') {
    action = enumValue(item.action, actions);
    Object.assign(options, { candidate_id: identifier(item.candidateId), action, idempotency_key: identifier(item.requestId) });
    if (item.edited !== undefined) options.edited = draft(item.edited, true);
  }
  if (operation === 'get') Object.assign(options, { memory_id: identifier(item.memoryId), revision: revision(item.revision) });
  const body = Buffer.from(JSON.stringify({ instance_id: instanceId, scope: 'workspace', workspace_id: workspaceId,
    ...(write ? { user_intent: true } : {}), ...options }));
  if (body.length > requestLimits.maxBytes) throw new Error('Memory request exceeds its byte limit');
  return {
    path: '/memory/v1/' + (operation === 'get' ? 'get' : 'candidate-' + operation), body, write,
    decode(status, raw) {
      const result = object(decodeContractJson(new TextDecoder('utf-8', { fatal: true }).decode(raw), { limits }));
      if (status !== 200) {
        const code = text(result.error_code, 64);
        if (Object.keys(result).length !== 1 || !errorCodes[status]?.includes(code)) throw new Error('Invalid memory error');
        return { ok: false, code, uncertain: write && status >= 500 };
      }
      if (result.contract_version !== 'memory.v1' || result.instance_id !== instanceId) throw new Error('Memory instance mismatch');
      if (operation === 'list') {
        if (!Array.isArray(result.candidates) || result.candidates.length > 20) throw new Error('Invalid memory candidates');
        const candidates = result.candidates.map((item) => candidate(item, workspaceId));
        if (candidates.some((item) => item.review === 'closed')) throw new Error('Invalid pending memory candidate');
        return { ok: true, operation, candidates };
      }
      if (operation === 'propose') {
        const proposed = candidate(result.candidate, workspaceId);
        if (proposed.source.runId !== options.run_id) throw new Error('Memory Run mismatch');
        return { ok: true, operation, candidate: proposed };
      }
      const saves = action === 'accept' || action === 'replace' || action === 'keep_both';
      if (operation === 'review' && !saves) {
        if (result.record !== null) throw new Error('Unexpected memory record');
        return { ok: true, operation };
      }
      const record = object(result.record);
      workspace(record.scope, workspaceId);
      if (operation === 'review') {
        if (record.kind !== 'task_experience') throw new Error('Unexpected memory kind');
        return { ok: true, operation };
      }
      if (record.memory_id !== options.memory_id || record.revision !== options.revision) throw new Error('Memory revision mismatch');
      return { ok: true, operation, details: draft(record) };
    },
  };
}
