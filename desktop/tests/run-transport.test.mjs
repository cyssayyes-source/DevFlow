import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import { BoundedSseDecoder, SseProtocolError } from '../dist/electron/main/backend/sse.js';
import { V2_EVENT_TYPES, RunEventCursor, appendMessageText, codePointLength } from '../dist/electron/main/backend/runProjection.js';

const encoder = new TextEncoder();
const encoded = (text) => encoder.encode(text);
const identity = (seq, overrides = {}) => ({ schema_version: 2, type: 'message.delta', run_id: 'run_1', seq, run_version: 2, ...overrides });
const frame = (event) => ({ id: `${event.run_id}:${event.seq}`, event: event.type });
const ready = () => {
  const cursor = new RunEventCursor('run_1');
  assert.equal(cursor.acceptSnapshot(cursor.beginSnapshot(), { id: 'run_1', version: 2, last_event_seq: 5 }), true);
  return cursor;
};

test('SSE preserves split UTF-8 and accepts LF, CRLF and CR framing', () => {
  for (const newline of ['\n', '\r\n', '\r']) {
    const decoder = new BoundedSseDecoder();
    const bytes = encoded(`: heartbeat${newline}${newline}id: run_1:6${newline}event: message.delta${newline}data: {"text":"\u4e2d\u6587\u{1f680}"}${newline}${newline}`);
    const events = [];
    for (const byte of bytes) events.push(...decoder.push(new Uint8Array([byte])));
    decoder.finish();
    assert.deepEqual(events, [{ id: 'run_1:6', event: 'message.delta', data: '{"text":"\u4e2d\u6587\u{1f680}"}' }]);
  }
});

test('SSE multiline data uses newlines and removes only one optional space', () => {
  const decoder = new BoundedSseDecoder();
  assert.deepEqual(decoder.push(encoded('id: one\nevent: kind\ndata: first\ndata:  second\nignored: value\n\n')), [
    { id: 'one', event: 'kind', data: 'first\n second' },
  ]);
});

test('SSE never inherits an id into a later durable frame', () => {
  const decoder = new BoundedSseDecoder();
  const frames = decoder.push(encoded('id: one\nevent: kind\ndata: first\n\nevent: kind\ndata: second\n\n'));
  assert.equal(frames[1].id, '');
});

test('SSE comments, unknown fields and incomplete EOF frames do not emit events', () => {
  const decoder = new BoundedSseDecoder();
  assert.deepEqual(decoder.push(encoded(': keepalive\n\nretry: 1\n\nid: unfinished\ndata: incomplete\n')), []);
  decoder.finish();
  assert.throws(() => decoder.push(encoded('\n')), { code: 'SSE_CLOSED' });
});

test('SSE rejects invalid UTF-8 including a truncated scalar at EOF', () => {
  const invalid = new BoundedSseDecoder();
  assert.throws(() => invalid.push(new Uint8Array([0xff])), { code: 'SSE_INVALID_UTF8' });
  assert.throws(() => invalid.push(encoded('data: x\n\n')), { code: 'SSE_CLOSED' });
  const truncated = new BoundedSseDecoder();
  truncated.push(new Uint8Array([0xf0, 0x9f]));
  assert.throws(() => truncated.finish(), { code: 'SSE_INVALID_UTF8' });
});

test('SSE enforces chunk, line, accumulated frame and frame-count limits', () => {
  const cases = [
    [new BoundedSseDecoder({ maxChunkBytes: 4 }), '12345'],
    [new BoundedSseDecoder({ maxLineBytes: 4 }), '\u4e2d\u6587'],
    [new BoundedSseDecoder({ maxLineBytes: 8, maxFrameBytes: 16 }), 'data: a\ndata: b\ndata: c\n\n'],
    [new BoundedSseDecoder({ maxFramesPerChunk: 1 }), 'data: a\n\ndata: b\n\n'],
  ];
  for (const [decoder, input] of cases) {
    assert.throws(() => decoder.push(encoded(input)), (error) => error instanceof SseProtocolError && error.code === 'SSE_LIMIT_EXCEEDED');
    assert.throws(() => decoder.push(encoded('x')), { code: 'SSE_CLOSED' });
  }
  const decoder = new BoundedSseDecoder({ maxLineBytes: 8 });
  decoder.push(encoded('1234'));
  assert.throws(() => decoder.push(encoded('56789')), { code: 'SSE_LIMIT_EXCEEDED' });
});

test('SSE bounds unterminated comment floods and CRLF across chunks', () => {
  const decoder = new BoundedSseDecoder({ maxLineBytes: 8, maxFrameBytes: 16 });
  decoder.push(encoded(':a\r'));
  decoder.push(encoded('\n:a\r'));
  decoder.push(encoded('\n:a\r'));
  decoder.push(encoded('\n:a\r'));
  assert.throws(() => decoder.push(encoded('\n:a\r')), { code: 'SSE_LIMIT_EXCEEDED' });
});

test('SSE limit configuration rejects invalid values', () => {
  for (const options of [{ maxLineBytes: 0 }, { maxChunkBytes: Infinity }, { maxLineBytes: 10, maxFrameBytes: 9 }]) {
    assert.throws(() => new BoundedSseDecoder(options), RangeError);
  }
});

test('desktop known-event set matches every frozen v2 event without extras', async () => {
  const schema = JSON.parse(await readFile(new URL('../../contracts/schemas/v2/events.schema.json', import.meta.url), 'utf8'));
  assert.deepEqual([...V2_EVENT_TYPES].sort(), schema.oneOf.map((entry) => entry.properties.type.const).sort());
});

test('cursor requires a snapshot before subscription and deduplicates replay', () => {
  const cursor = new RunEventCursor('run_1');
  assert.equal(cursor.afterSequence, null);
  const event = identity(1);
  assert.equal(cursor.reduce(frame(event), event, '', () => assert.fail()).kind, 'refresh');
  const active = ready();
  assert.equal(active.afterSequence, 5);
  const next = identity(6);
  assert.deepEqual(active.reduce(frame(next), next, 'old', (state) => `${state}+new`), { kind: 'applied', value: 'old+new' });
  assert.deepEqual(active.reduce(frame(next), next, 'old+new', () => assert.fail()), { kind: 'duplicate' });
  assert.equal(active.afterSequence, 6);
});

test('cursor rejects gaps, envelope mismatches, unsafe counters and version regressions', () => {
  const invalid = [
    [identity(7), undefined, 'sequence_gap'],
    [identity(6, { run_id: 'run_2' }), undefined, 'invalid_event'],
    [identity(6), { id: 'run_1:5', event: 'message.delta' }, 'invalid_event'],
    [identity(6), { id: 'run_1:6', event: 'tool.started' }, 'invalid_event'],
    [identity(Number.MAX_SAFE_INTEGER + 1), undefined, 'invalid_event'],
    [identity(6, { run_version: 1 }), undefined, 'version_regressed'],
    [identity(6, { schema_version: 3 }), undefined, 'unsupported_event'],
    [identity(6, { type: 'unknown.control' }), undefined, 'unsupported_event'],
  ];
  for (const [event, suppliedFrame, reason] of invalid) {
    const cursor = ready();
    assert.deepEqual(cursor.reduce(suppliedFrame ?? frame(event), event, null, () => assert.fail()), { kind: 'refresh', reason });
    assert.equal(cursor.lastEventSequence, 5);
    assert.equal(cursor.afterSequence, null);
  }
});

test('cursor does not advance when the projection cannot consume an event', () => {
  const cursor = ready();
  const event = identity(6);
  assert.deepEqual(cursor.reduce(frame(event), event, null, () => { throw new Error('Invalid payload'); }), { kind: 'refresh', reason: 'projection_failed' });
  assert.equal(cursor.lastEventSequence, 5);
});

test('late HTTP snapshots cannot overwrite a newer request or newer SSE state', () => {
  const cursor = ready();
  const first = cursor.beginSnapshot();
  const second = cursor.beginSnapshot();
  assert.equal(cursor.acceptSnapshot(first, { id: 'run_1', version: 9, last_event_seq: 100 }), false);
  const event = identity(6, { run_version: 3 });
  cursor.reduce(frame(event), event, '', (state) => state);
  assert.equal(cursor.acceptSnapshot(second, { id: 'run_1', version: 2, last_event_seq: 5 }), false);
  assert.equal(cursor.acceptSnapshot(second, { id: 'run_1', version: 3, last_event_seq: 6 }), true);
  assert.equal(cursor.acceptSnapshot(second, { id: 'run_1', version: 4, last_event_seq: 7 }), false);
});

test('410 invalidates in-flight snapshots and requires a fresh consistent snapshot', () => {
  const cursor = ready();
  const stale = cursor.beginSnapshot();
  cursor.handleHttpStatus(410);
  assert.equal(cursor.refreshReason, 'cursor_expired');
  assert.equal(cursor.acceptSnapshot(stale, { id: 'run_1', version: 2, last_event_seq: 5 }), false);
  assert.equal(cursor.acceptSnapshot(cursor.beginSnapshot(), { id: 'run_1', version: 2, last_event_seq: 5 }), true);
  assert.equal(cursor.afterSequence, 5);
  cursor.handleHttpStatus(503);
  assert.equal(cursor.afterSequence, 5);
});

test('invalid snapshot identity or version never replaces the cursor', () => {
  for (const run of [{ id: 'run_2', version: 2, last_event_seq: 5 }, { id: 'run_1', version: 0, last_event_seq: 5 }]) {
    const cursor = ready();
    assert.equal(cursor.acceptSnapshot(cursor.beginSnapshot(), run), false);
    assert.equal(cursor.refreshReason, 'invalid_snapshot');
    assert.equal(cursor.lastEventSequence, 5);
  }
  for (const id of ['bad:id', 'bad.id', '', '../root']) assert.throws(() => new RunEventCursor(id));
});

const message = () => ({ id: 'msg_1', version: 1, content: 'a\u{1f680}', content_offset: 2, status: 'draft', source: 'preserved' });
const delta = (overrides = {}) => ({ message_id: 'msg_1', message_version: 2, start_offset: 2, end_offset: 5, text: '\u4e2de\u0301', ...overrides });

test('message text uses code points without Unicode normalization or metadata loss', () => {
  const original = message();
  const merged = appendMessageText(original, delta());
  assert.equal(merged.content, 'a\u{1f680}\u4e2de\u0301');
  assert.equal(merged.content_offset, 5);
  assert.equal(merged.source, 'preserved');
  assert.equal(original.content, 'a\u{1f680}');
  assert.equal(codePointLength('\u{1f680}'), 1);
});

test('message gaps, invalid versions, scalar errors and size overflow require a snapshot', () => {
  for (const value of [delta({ start_offset: 3 }), delta({ message_version: 3 }), delta({ end_offset: 6 }),
    delta({ message_id: 'other' }), delta({ text: '' }), delta({ text: '\ud800' })]) {
    assert.throws(() => appendMessageText(message(), value), TypeError);
  }
  assert.throws(() => appendMessageText({ ...message(), status: 'final' }, delta()), TypeError);
  assert.throws(() => appendMessageText(message(), delta(), 4), TypeError);
  assert.throws(() => codePointLength('\udfff'), TypeError);
});
