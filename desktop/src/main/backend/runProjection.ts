import type { SseFrame } from './sse.js';

// Checked against the frozen v2 schema by the desktop contract test.
export const V2_EVENT_TYPES = Object.freeze([
  'run.created', 'run.status_changed', 'message.delta', 'message.finalized',
  'tool.planned', 'tool.started', 'tool.completed', 'approval.requested',
  'approval.decided', 'approval.invalidated', 'run.finished', 'file_change.updated',
  'change_set.updated', 'validation.recorded', 'model.attempt_completed', 'budget.updated',
  'run.pause_requested', 'run.paused', 'run.continued', 'question.requested',
  'question.answered', 'question.withdrawn', 'question.expired', 'input.received',
  'input.applied', 'input.not_applied', 'message.usage_changed',
] as const);

const eventTypes = new Set<string>(V2_EVENT_TYPES);
const idPattern = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;

/** A projection of an already schema-validated v2 event, not a wire DTO validator. */
export interface EventIdentity {
  readonly schema_version: number;
  readonly type: string;
  readonly run_id: string;
  readonly seq: number;
  readonly run_version: number;
}

export interface SnapshotIdentity {
  readonly id: string;
  readonly version: number;
  readonly last_event_seq: number;
}

export type RefreshReason = 'initial' | 'cursor_expired' | 'invalid_event' | 'unsupported_event'
  | 'sequence_gap' | 'version_regressed' | 'projection_failed' | 'invalid_snapshot';

type ProjectionResult<T> = { readonly kind: 'applied'; readonly value: T }
  | { readonly kind: 'duplicate' }
  | { readonly kind: 'refresh'; readonly reason: RefreshReason };

function counter(value: number, minimum = 0): boolean {
  return Number.isSafeInteger(value) && value >= minimum;
}

/** One cursor per Run. Snapshot tickets invalidate late HTTP responses. */
export class RunEventCursor {
  private sequence = 0;
  private version = 0;
  private snapshotTicket = 0;
  private refresh: RefreshReason | null = 'initial';

  constructor(readonly runId: string, private readonly protocol: 'frozen-v2' | 'logical-observation.v1' | 'logical-observation.v2' = 'frozen-v2') {
    if (!idPattern.test(runId)) throw new TypeError('Invalid Run identity');
    if (!['frozen-v2', 'logical-observation.v1', 'logical-observation.v2'].includes(protocol)) throw new TypeError('Invalid observation protocol');
  }

  get lastEventSequence(): number { return this.sequence; }
  get refreshReason(): RefreshReason | null { return this.refresh; }
  get afterSequence(): number | null { return this.refresh === null ? this.sequence : null; }

  beginSnapshot(): number {
    this.snapshotTicket += 1;
    return this.snapshotTicket;
  }

  acceptSnapshot(ticket: number, run: SnapshotIdentity): boolean {
    if (ticket !== this.snapshotTicket || ticket < 1) return false;
    if (run.id !== this.runId || !counter(run.version, 1) || !counter(run.last_event_seq)) {
      this.refresh = 'invalid_snapshot';
      return false;
    }
    if (run.last_event_seq < this.sequence || run.version < this.version) return false;
    this.sequence = run.last_event_seq;
    this.version = run.version;
    this.refresh = null;
    this.snapshotTicket += 1;
    return true;
  }

  requireSnapshot(reason: RefreshReason): void {
    this.refresh = reason;
    this.snapshotTicket += 1;
  }

  handleHttpStatus(status: number): void {
    if (status === 410) this.requireSnapshot('cursor_expired');
  }

  reduce<T, E extends EventIdentity>(frame: Pick<SseFrame, 'id' | 'event'>, event: E, current: T,
    reducer: (state: T, event: E) => T): ProjectionResult<T> {
    if (this.refresh !== null) return { kind: 'refresh', reason: this.refresh };
    const reject = (reason: RefreshReason): ProjectionResult<T> => {
      this.requireSnapshot(reason);
      return { kind: 'refresh', reason };
    };
    const supported = event.schema_version === 2 && eventTypes.has(event.type)
      && (this.protocol === 'frozen-v2' || event.type !== 'budget.updated');
    const accounting = this.protocol !== 'frozen-v2' && event.schema_version === 3 && event.type === 'accounting.updated';
    if (!supported && !accounting) return reject('unsupported_event');
    if (event.run_id !== this.runId || !counter(event.seq, 1) || !counter(event.run_version, 1)
      || frame.id !== `${this.runId}:${event.seq}` || frame.event !== event.type) return reject('invalid_event');
    if (event.seq <= this.sequence) return { kind: 'duplicate' };
    if (event.seq !== this.sequence + 1) return reject('sequence_gap');
    if (event.run_version < this.version) return reject('version_regressed');
    let value: T;
    try { value = reducer(current, event); }
    catch { return reject('projection_failed'); }
    this.sequence = event.seq;
    this.version = event.run_version;
    return { kind: 'applied', value };
  }
}

export interface MessageText {
  readonly id: string;
  readonly version: number;
  readonly content: string;
  readonly content_offset: number;
  readonly status: 'draft' | 'final' | 'partial';
}

export interface MessageTextDelta {
  readonly message_id: string;
  readonly message_version: number;
  readonly start_offset: number;
  readonly end_offset: number;
  readonly text: string;
}

export function codePointLength(text: string): number {
  let length = 0;
  for (const point of text) {
    const value = point.codePointAt(0)!;
    if (value >= 0xd800 && value <= 0xdfff) throw new TypeError('Unpaired Unicode surrogate');
    length += 1;
  }
  return length;
}

/** Merge text only after full DTO/provenance validation. Missing content_ref is not empty text. */
export function appendMessageText<T extends MessageText>(message: T, delta: MessageTextDelta,
  maxCodePoints = 65536): T {
  if (!counter(maxCodePoints, 1) || message.id !== delta.message_id || message.status !== 'draft'
    || !counter(message.version, 1) || !counter(delta.message_version, 1)
    || delta.message_version !== message.version + 1 || !counter(message.content_offset)
    || message.content_offset !== codePointLength(message.content)
    || delta.start_offset !== message.content_offset || !counter(delta.end_offset)
    || delta.text.length === 0 || codePointLength(delta.text) > 16384
    || delta.end_offset !== delta.start_offset + codePointLength(delta.text)
    || delta.end_offset > maxCodePoints) {
    throw new TypeError('Message delta requires an authoritative snapshot');
  }
  return { ...message, version: delta.message_version, content: message.content + delta.text, content_offset: delta.end_offset };
}
