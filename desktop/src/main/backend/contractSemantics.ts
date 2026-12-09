import type { BackendOperation } from './httpTransport.js';
import { BackendContractError } from './contractJson.js';

interface RunFacts {
  id: string; session_id: string; workspace_id: string; status: string;
  applied_input_seq: number; received_input_seq: number; context_revision: number;
  cancel_requested_at?: string | null; result_message_id?: string | null;
  blocking_question_id: string | null; blocking_approval_id: string | null;
}
interface ContextFacts { run_id: string; context_revision: number; based_input_seq: number }
interface MessageFacts {
  id: string; session_id: string; run_id: string | null; status: string;
  content?: string; content_offset: number; based_input_seq: number | null;
  context_revision: number | null; usage_class: string; source_input_entry_id: string | null;
}
interface MessagePage { items: readonly MessageFacts[] }
interface InputFacts { id: string; run_id: string; input_seq: number; status: string; message_id: string }
interface InputPage {
  items: readonly InputFacts[]; applied_input_seq: number; received_input_seq: number;
  context_revision: number; next_after_input_seq: number | null;
}
interface ApprovalFacts extends ContextFacts {
  id: string; call_id: string; status: string;
  review: { tool_name: string; tool_version: number; arguments_display: { mode: string; fields?: readonly { path: string }[] } };
}
interface QuestionField {
  type: string; minLength?: number; maxLength?: number; minItems?: number; maxItems?: number;
  minimum?: number; maximum?: number; items?: { enum: readonly string[] };
}
export interface QuestionFacts extends ContextFacts {
  question_id: string; status: string;
  response_schema: { properties: Record<string, QuestionField>; required: readonly string[] };
}
interface BudgetLimits {
  max_attempts_per_step: number; max_model_attempts: number;
  max_output_tokens_per_attempt: number; max_total_tokens: number;
}
interface SnapshotFacts {
  run: RunFacts; inputs: InputPage; messages: MessagePage; question: QuestionFacts | null; approval: ApprovalFacts | null;
  validation_records: readonly { run_id: string }[];
  tools: readonly { context_revision: number; based_input_seq: number; call_id: string; tool_name: string; tool_version: number }[];
}
interface SessionFacts { id: string; workspace_id: string; current_run: RunFacts | null }
interface ReceiptFacts { run: RunFacts; input?: InputFacts; approval?: ApprovalFacts }

const terminal = new Set(['succeeded', 'failed', 'cancelled']);
const stopped = new Set([...terminal, 'cancelling']);
const transitions: Readonly<Record<string, readonly string[]>> = {
  queued: ['running', 'cancelled', 'failed'],
  running: ['waiting_approval', 'waiting_input', 'recovering', 'cancelling', 'succeeded', 'failed'],
  waiting_approval: ['running', 'failed', 'recovering', 'cancelling'],
  waiting_input: ['running', 'failed', 'recovering', 'cancelling'],
  recovering: ['running', 'waiting_approval', 'waiting_input', 'cancelling', 'succeeded', 'failed', 'recovery_required'],
  recovery_required: ['recovering', 'cancelling'],
  cancelling: ['recovering', 'recovery_required', 'cancelled'],
  succeeded: [], failed: [], cancelled: [],
};

function requireFact(condition: boolean): asserts condition {
  if (!condition) throw new BackendContractError('CONTRACT_INVARIANT_VIOLATION');
}

function length(text: string): number { return [...text].length; }

export function validateBudgetFacts(value: unknown): void {
  const limits = value as BudgetLimits;
  requireFact(limits.max_attempts_per_step <= limits.max_model_attempts
    && limits.max_output_tokens_per_attempt <= limits.max_total_tokens);
}

function validateRun(run: RunFacts): void {
  requireFact(run.applied_input_seq <= run.received_input_seq);
  if (run.status === 'succeeded') {
    requireFact(run.applied_input_seq === run.received_input_seq && run.cancel_requested_at == null);
  }
}

function validateMessages(page: MessagePage, run?: RunFacts): void {
  const identifiers = new Set<string>();
  let sessionId = run?.session_id;
  for (const message of page.items) {
    requireFact(!identifiers.has(message.id));
    identifiers.add(message.id);
    sessionId ??= message.session_id;
    requireFact(message.session_id === sessionId);
    if (run) requireFact(message.run_id === null || message.run_id === run.id);
    if (message.content !== undefined) requireFact(length(message.content) === message.content_offset);
    if (run) {
      requireFact(message.based_input_seq === null || message.based_input_seq <= run.received_input_seq);
      requireFact(message.context_revision === null || message.context_revision <= run.context_revision);
      if (message.usage_class === 'run_result') requireFact(terminal.has(run.status) && message.id === run.result_message_id);
      if (message.id === run.result_message_id) {
        requireFact(message.run_id === run.id && message.usage_class === 'run_result' && message.status === 'final');
        requireFact(message.context_revision === run.context_revision && message.based_input_seq === run.applied_input_seq);
      }
    }
  }
}

function validateInputs(page: InputPage, run?: RunFacts): void {
  requireFact(page.applied_input_seq <= page.received_input_seq);
  if (run) {
    for (const field of ['applied_input_seq', 'received_input_seq', 'context_revision'] as const) requireFact(page[field] === run[field]);
  }
  let previous: number | undefined;
  let runId = run?.id;
  const identifiers = new Set<string>();
  for (const entry of page.items) {
    requireFact(previous === undefined || entry.input_seq === previous + 1);
    previous = entry.input_seq;
    requireFact(!identifiers.has(entry.id));
    identifiers.add(entry.id);
    runId ??= entry.run_id;
    requireFact(entry.run_id === runId && entry.input_seq <= page.received_input_seq);
    requireFact((entry.status === 'applied') === (entry.input_seq <= page.applied_input_seq));
    if (run && terminal.has(run.status)) requireFact(entry.status !== 'received');
  }
  if (page.next_after_input_seq !== null) {
    requireFact(previous !== undefined && page.next_after_input_seq === previous && page.next_after_input_seq < page.received_input_seq);
  }
  if (previous !== undefined && previous < page.received_input_seq) requireFact(page.next_after_input_seq !== null);
}

function validateContext(value: ContextFacts, run: RunFacts): void {
  requireFact(value.run_id === run.id && value.context_revision <= run.context_revision && value.based_input_seq <= run.received_input_seq);
}

function validateApproval(approval: ApprovalFacts, run: RunFacts): void {
  validateContext(approval, run);
  const display = approval.review.arguments_display;
  if (display.mode === 'inline') {
    const paths = display.fields!.map((field) => field.path);
    requireFact(paths.length === new Set(paths).size);
  }
}

export function validateQuestionFacts(question: QuestionFacts): void {
  const schema = question.response_schema;
  requireFact(schema.required.every((key) => Object.hasOwn(schema.properties, key)));
  for (const field of Object.values(schema.properties)) {
    for (const [lower, upper] of [['minLength', 'maxLength'], ['minItems', 'maxItems'], ['minimum', 'maximum']] as const) {
      if (field[lower] !== undefined && field[upper] !== undefined) requireFact(field[lower]! <= field[upper]!);
    }
    if (field.type === 'array') requireFact(field.maxItems! <= field.items!.enum.length);
  }
}

/** Called only after the complete snapshot schema has validated the wire document. */
export function validateSnapshotFacts(value: unknown, questionValidator: (value: QuestionFacts) => void,
  toolIdentityMatch?: (tool: { tool_name: string; tool_version: number }, review: { tool_name: string; tool_version: number }) => boolean): void {
  const snapshot = value as SnapshotFacts;
  const run = snapshot.run;
  validateRun(run);
  validateInputs(snapshot.inputs, run);
  validateMessages(snapshot.messages, run);
  const entries = new Map(snapshot.inputs.items.map((entry) => [entry.id, entry]));
  for (const message of snapshot.messages.items) {
    const entry = message.source_input_entry_id === null ? undefined : entries.get(message.source_input_entry_id);
    if (entry) requireFact(entry.message_id === message.id && entry.run_id === message.run_id);
  }
  for (const [key, blocker] of [['question', 'blocking_question_id'], ['approval', 'blocking_approval_id']] as const) {
    const resource = snapshot[key];
    const id = resource === null ? null : 'question_id' in resource ? resource.question_id : resource.id;
    requireFact(id === run[blocker]);
    if (!resource) continue;
    validateContext(resource, run);
    if (resource.status === 'pending') requireFact(resource.context_revision === run.context_revision && resource.based_input_seq === run.applied_input_seq);
    if (key === 'question') {
      questionValidator(resource as QuestionFacts);
      if (run.status === 'waiting_input') requireFact(resource.status === 'pending');
    } else {
      validateApproval(resource as ApprovalFacts, run);
      if (run.status === 'waiting_approval') requireFact(resource.status === 'pending');
    }
  }
  for (const record of snapshot.validation_records) requireFact(record.run_id === run.id);
  for (const tool of snapshot.tools) {
    requireFact(tool.context_revision <= run.context_revision && tool.based_input_seq <= run.received_input_seq);
    if (snapshot.approval?.call_id === tool.call_id) {
      requireFact(toolIdentityMatch ? toolIdentityMatch(tool, snapshot.approval.review)
        : tool.tool_name === snapshot.approval.review.tool_name && tool.tool_version === snapshot.approval.review.tool_version);
    }
  }
}

function validateSession(session: SessionFacts): void {
  if (session.current_run) {
    validateRun(session.current_run);
    requireFact(session.current_run.session_id === session.id && session.current_run.workspace_id === session.workspace_id);
  }
}

/** All inputs have already passed the complete frozen JSON Schema before these casts. */
export function validateResponseFacts(operation: BackendOperation, value: unknown, questionValidator: (question: QuestionFacts) => void): void {
  if (Object.hasOwn(value as object, 'error')) {
    const current = (value as { error: { details: { current_run?: RunFacts } } }).error.details.current_run;
    if (current) validateRun(current);
    return;
  }
  switch (operation) {
    case 'getRun':
      validateSnapshotFacts(value as SnapshotFacts, questionValidator);
      validateBudgetFacts((value as { budget: { limits: BudgetLimits } }).budget.limits);
      break;
    case 'createRun': case 'retryRun': case 'cancelRun': case 'recoverRun': {
      const run = value as RunFacts & { retry_of_run_id: string | null };
      validateRun(run);
      if (operation === 'retryRun') requireFact(run.id !== run.retry_of_run_id);
      break;
    }
    case 'pauseRun': case 'continueRun': case 'submitGuidance': case 'answerQuestion': case 'decideApproval': {
      const { run, input, approval } = value as ReceiptFacts;
      validateRun(run);
      if (input) requireFact(input.run_id === run.id && run.applied_input_seq < input.input_seq && input.input_seq <= run.received_input_seq);
      if (approval) validateApproval(approval, run);
      if (operation === 'answerQuestion' || operation === 'decideApproval') requireFact(run.status === 'running');
      else requireFact(!stopped.has(run.status));
      break;
    }
    case 'listMessages': validateMessages(value as MessagePage); break;
    case 'listInputs': validateInputs(value as InputPage); break;
    case 'createSession': validateSession(value as SessionFacts); break;
    case 'listSessions': for (const session of (value as { items: SessionFacts[] }).items) validateSession(session); break;
    case 'getCurrentValidation': {
      const body = value as { run_id: string; records: { run_id: string }[] };
      requireFact(body.records.every((record) => record.run_id === body.run_id));
      break;
    }
    case 'listArtifacts': {
      for (const artifact of (value as { items: { id: string; source_artifact_id: string }[] }).items) requireFact(artifact.id !== artifact.source_artifact_id);
      break;
    }
  }
}

export function validateEventFacts(value: unknown, questionValidator: (question: QuestionFacts) => void): void {
  const event = value as { type: string; run_id: string; payload: unknown };
  if (event.type === 'run.status_changed') {
    const payload = event.payload as { from: string; to: string };
    requireFact(transitions[payload.from]?.includes(payload.to) === true);
  } else if (event.type === 'message.delta') {
    const payload = event.payload as { start_offset: number; end_offset: number; text: string };
    requireFact(payload.end_offset === payload.start_offset + length(payload.text));
  } else if (event.type === 'message.finalized') {
    const payload = event.payload as { content?: string; content_offset: number };
    if (payload.content !== undefined) requireFact(payload.content_offset === length(payload.content));
  } else if (event.type === 'input.applied') {
    const payload = event.payload as { from_seq: number; to_seq: number; context_revision: number; previous_context_revision: number };
    requireFact(payload.from_seq <= payload.to_seq && payload.context_revision === payload.previous_context_revision + 1);
  } else if (event.type === 'question.requested') {
    const question = event.payload as QuestionFacts;
    questionValidator(question);
    requireFact(question.run_id === event.run_id);
  }
}
