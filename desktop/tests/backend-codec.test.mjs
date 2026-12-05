import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { BackendContractError, FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';
import { BackendHttpTransport } from '../dist/electron/main/backend/httpTransport.js';
import { frozenSourceHashes } from '../dist/electron/main/backend/frozenContracts.generated.js';
import { checkContractJson } from '../dist/electron/main/backend/contractJson.js';

const desktop = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const root = path.dirname(desktop);
const candidate = path.join(root, '.venv-contracts', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python');
const oracle = path.join(desktop, 'tests/backend-codec-reference.py');
const options = { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }, maxBuffer: 16 * 1024 * 1024 };
const fixtures = JSON.parse(execFileSync(python, [oracle, '--fixtures'], options));
const codec = new FrozenV2BackendContractCodec();
const clone = (value) => structuredClone(value);
const framing = (body) => ({ id: `${body.run_id}:${body.seq}`, event: body.type, data: JSON.stringify(body) });
const errorBody = () => ({ request_id: 'request_demo', error: { code: 'UNAUTHENTICATED', message: 'Authentication required', retryable: false, details: {} } });
const validationRecord = (runId) => ({ id: 'validation_demo', run_id: runId, call_id: null, observed_result: 'passed',
  scope_hash: 'a'.repeat(64), environment_hash: 'b'.repeat(64), recorded_at: '2026-12-05T00:00:00Z' });

function requestFor(operation, entry) {
  if (operation === 'streamRunEvents') return { operation, id: entry.id, afterSequence: entry.query.after_seq };
  return { operation, ...('id' in entry ? { id: entry.id } : {}),
    ...('body' in entry ? { body: clone(entry.body) } : {}), ...('query' in entry ? { query: clone(entry.query) } : {}),
    ...(entry.headers?.['Idempotency-Key'] ? { idempotencyKey: entry.headers['Idempotency-Key'] } : {}) };
}

test('bundle check is reproducible and tracks only frozen release files plus semantic sources', async () => {
  execFileSync(process.execPath, [path.join(desktop, 'scripts/generate-backend-contracts.mjs'), '--check'], { cwd: desktop, encoding: 'utf8' });
  const baseline = JSON.parse(await readFile(path.join(root, 'contracts/baselines/2.0.0.json'), 'utf8'));
  const expected = Object.keys(baseline.files).filter((name) => name.endsWith('.schema.json')).map((name) => `contracts/${name}`).sort();
  assert.deepEqual(Object.keys(frozenSourceHashes).filter((name) => name.endsWith('.schema.json')).sort(), expected);
  for (const name of ['api.py', 'events.py', 'questions.py', 'validation.py']) assert.ok(frozenSourceHashes[`contracts/${name}`]);
  for (const [name, expectedHash] of Object.entries(frozenSourceHashes)) {
    const normalized = (await readFile(path.join(root, name), 'utf8')).replaceAll('\r\n', '\n');
    assert.equal(createHash('sha256').update(normalized).digest('hex'), expectedHash);
    const windowsCheckout = normalized.replaceAll('\n', '\r\n');
    assert.equal(createHash('sha256').update(windowsCheckout.replaceAll('\r\n', '\n')).digest('hex'), expectedHash);
  }
});

test('every frozen v2 request and success response passes without modifying input', () => {
  assert.equal(Object.keys(fixtures.http).length, 19);
  for (const [operation, entry] of Object.entries(fixtures.http)) {
    const request = requestFor(operation, entry);
    const before = clone(request);
    codec.validateRequest(request);
    assert.deepEqual(request, before);
    if (operation !== 'streamRunEvents') {
      const response = clone(entry.response);
      codec.validateResponse(operation, entry.status, response);
      assert.deepEqual(response, entry.response);
    }
    codec.validateResponse(operation, 401, errorBody());
  }
});

test('all 27 frozen v2 events pass full schema and semantic validation', () => {
  assert.equal(Object.keys(fixtures.events).length, 27);
  for (const body of Object.values(fixtures.events)) codec.validateEvent(framing(body), body);
});

test('strict decoder rejects duplicate keys even when values match or names use escaped spelling', () => {
  for (const value of ['{"a":1,"a":1}', '{"a":1,"a":2}', '{"a":1,"\\u0061":1}', '{"nested":{"x":null,"x":null}}', '{"__proto__":{},"__proto__":{}}']) {
    assert.throws(() => codec.decodeJson(value), { code: 'DUPLICATE_JSON_KEY' });
  }
});

test('strict decoder rejects JSONC extensions, malformed input and nonfinite literals', () => {
  for (const value of ['{"x":1,}', '[1,]', '{/*x*/"a":1}', '// comment\n{}', '[NaN]', '[Infinity]', '[01]', '{"a":undefined}', '{} {}', '', '"unterminated', '\ufeff{}']) {
    assert.throws(() => codec.decodeJson(value), BackendContractError);
  }
});

test('numbers cannot silently overflow, underflow, truncate or escape the safe integer range', () => {
  for (const value of ['9007199254740992', '-9007199254740992', '9007199254740991.5', '9007199254740990.5', '1e400', '1e-400', '0.123456789012345678901']) {
    assert.throws(() => codec.decodeJson(value), { code: 'UNSAFE_JSON_NUMBER' });
  }
  assert.deepEqual(codec.decodeJson('[9007199254740991,-9007199254740991,0.1,1.23e3,0.0000123]'),
    [Number.MAX_SAFE_INTEGER, Number.MIN_SAFE_INTEGER, 0.1, 1230, 0.0000123]);
});

test('Unicode scalar validation preserves valid pairs and rejects lone surrogates in keys/values', () => {
  assert.deepEqual(codec.decodeJson('{"text":"A\\ud83d\\ude00\u4e2de\u0301"}'), { text: 'A\u{1f600}\u4e2de\u0301' });
  for (const value of ['"\\ud800"', '"\\udfff"', '{"\\ud800":1}', '"\ud800"']) {
    assert.throws(() => codec.decodeJson(value), { code: 'INVALID_JSON_SCALAR' });
  }
});

test('decoding enforces bytes, node count and depth before excessive nesting reaches the parser', () => {
  assert.throws(() => codec.decodeJson(' '.repeat(4 * 1024 * 1024 + 1)), { code: 'JSON_LIMIT_EXCEEDED' });
  assert.throws(() => codec.decodeJson('['.repeat(1000) + '0' + ']'.repeat(1000)), { code: 'JSON_LIMIT_EXCEEDED' });
  assert.throws(() => codec.decodeJson(`[${'0,'.repeat(100_000)}0]`), { code: 'JSON_LIMIT_EXCEEDED' });
  assert.doesNotThrow(() => codec.decodeJson('['.repeat(64) + '0' + ']'.repeat(64)));
});

test('decoded values reject cycles, accessors, sparse arrays, hidden/symbol keys and non-JSON classes', () => {
  const cyclic = {};
  cyclic.self = cyclic;
  let getterCalls = 0;
  const accessor = { get secret() { getterCalls += 1; return 'private'; } };
  const sparse = new Array(2);
  const hidden = Object.defineProperty({}, 'hidden', { value: 1 });
  for (const value of [cyclic, accessor, sparse, hidden, { [Symbol('key')]: true }, new Date(), new Map(), NaN, Infinity, 9007199254740992, undefined, () => {}, { a: undefined }]) {
    assert.throws(() => checkContractJson(value), BackendContractError);
  }
  assert.equal(getterCalls, 0);
  const value = codec.decodeJson('{"__proto__":{"polluted":true},"constructor":1}');
  assert.equal(Object.getPrototypeOf(value), Object.prototype);
  assert.equal(Object.hasOwn(value, '__proto__'), true);
  assert.equal({}.polluted, undefined);
});

test('transport-facing request validation rejects privilege fields and enforces typed locations', () => {
  for (const operation of ['getHealth', 'listSessions']) {
    for (const addition of [{ url: 'http://example.com' }, { headers: {} }, { token: 'secret' }, { body: {} }, { id: 'other' }]) {
      assert.throws(() => codec.validateRequest({ operation, ...addition }), BackendContractError);
    }
  }
  const request = requestFor('pauseRun', fixtures.http.pauseRun);
  for (const bad of [{ ...request, idempotencyKey: '' }, { ...request, query: {} }, { operation: 'streamRunEvents', id: 'run_demo', afterSequence: 1, lastEventId: 'other:2' },
    { operation: 'streamRunEvents', id: 'run_demo', afterSequence: true }, { operation: 'toString' }]) {
    assert.throws(() => codec.validateRequest(bad), BackendContractError);
  }
});

test('precise response status map rejects undeclared success and treats stream validation separately', () => {
  assert.throws(() => codec.validateResponse('createRun', 200, fixtures.http.createRun.response), { code: 'UNDECLARED_HTTP_STATUS' });
  assert.throws(() => codec.validateResponse('getHealth', 500, errorBody()), { code: 'UNDECLARED_HTTP_STATUS' });
  codec.validateResponse('getRun', 500, errorBody());
  assert.throws(() => codec.validateResponse('streamRunEvents', 200, {}), { code: 'STREAM_VALIDATION_REQUIRED' });
  assert.throws(() => codec.validateResponse('unknown', 200, {}), { code: 'UNKNOWN_OPERATION' });
  for (const status of [true, 99, 600, 200.5, NaN, '200']) assert.throws(() => codec.validateResponse('getRun', status, {}), BackendContractError);
});

test('server diagnostics and rejected secret values never appear in contract errors', () => {
  const body = clone(fixtures.http.getRun.response);
  body.run.secret = 'private-value-should-never-appear';
  assert.throws(() => codec.validateResponse('getRun', 200, body), (error) => error instanceof BackendContractError && !JSON.stringify(error).includes(body.run.secret) && !error.message.includes(body.run.secret));
  assert.throws(() => codec.decodeJson('{"private-value-should-never-appear":1,"private-value-should-never-appear":2}'),
    (error) => !error.message.includes('private-value'));
});

function responseCase(operation, mutate, name) {
  const entry = fixtures.http[operation];
  const body = clone(entry.response);
  mutate(body);
  return { kind: 'response', operation, status: entry.status, body, name };
}

const semanticCases = [
  responseCase('createRun', (b) => { b.applied_input_seq = 1; }, 'run input watermarks'),
  responseCase('retryRun', (b) => { b.retry_of_run_id = b.id; }, 'retry identity'),
  responseCase('listSessions', (b) => { b.items[0].current_run.workspace_id = 'other'; }, 'session foreign workspace'),
  responseCase('listMessages', (b) => { b.items.push(clone(b.items[0])); }, 'duplicate message'),
  responseCase('listMessages', (b) => { const item = clone(b.items[0]); item.id = 'new'; item.session_id = 'other'; b.items.push(item); }, 'foreign session message'),
  responseCase('listMessages', (b) => { b.items[0].content_offset = 3; }, 'Unicode content offset'),
  responseCase('listInputs', (b) => { b.applied_input_seq = 2; }, 'input watermarks'),
  responseCase('listInputs', (b) => { b.items.push(clone(b.items[0])); }, 'duplicate input'),
  responseCase('listInputs', (b) => { const item = clone(b.items[0]); item.input_seq = 3; item.id = 'other'; b.items.push(item); b.received_input_seq = 3; }, 'input sequence gap'),
  responseCase('listInputs', (b) => { b.items[0].status = 'applied'; b.items[0].applied_at = b.items[0].received_at; }, 'application watermark mismatch'),
  responseCase('listInputs', (b) => { b.received_input_seq = 2; }, 'missing input page cursor'),
  responseCase('listInputs', (b) => { b.next_after_input_seq = 1; }, 'cursor on final input page'),
  responseCase('submitGuidance', (b) => { b.input.run_id = 'other'; }, 'foreign receipt input'),
  responseCase('submitGuidance', (b) => { b.run.received_input_seq = 0; }, 'receipt future input'),
  responseCase('submitGuidance', (b) => { b.run.status = 'cancelling'; }, 'stopped control receipt'),
  responseCase('answerQuestion', (b) => { b.run.status = 'waiting_input'; }, 'answer receipt continuation'),
  responseCase('decideApproval', (b) => { b.approval.run_id = 'other'; }, 'foreign approval'),
  responseCase('decideApproval', (b) => { b.approval.context_revision = 1; }, 'future approval context'),
  responseCase('decideApproval', (b) => { b.approval.review.arguments_display.fields.push(clone(b.approval.review.arguments_display.fields[0])); }, 'duplicate approval review path'),
  responseCase('getRun', (b) => { b.inputs.context_revision = 1; }, 'snapshot input revision'),
  responseCase('getRun', (b) => { b.question = null; }, 'snapshot blocker mismatch'),
  responseCase('getRun', (b) => { b.question.run_id = 'other'; }, 'foreign snapshot question'),
  responseCase('getRun', (b) => { b.question.context_revision = 1; }, 'future question context'),
  responseCase('getRun', (b) => { b.run.context_revision = b.inputs.context_revision = 1; }, 'stale pending question'),
  responseCase('getRun', (b) => { b.question.status = 'preparing'; }, 'waiting question not pending'),
  responseCase('getRun', (b) => { b.question.response_schema.required = ['missing']; }, 'missing required question field'),
  responseCase('getRun', (b) => { b.question.response_schema.properties.test = { type: 'string', title: 'Test', minLength: 3, maxLength: 2 }; }, 'inverted question text bounds'),
  responseCase('getRun', (b) => { b.question.response_schema.properties.test = { type: 'array', title: 'Test', maxItems: 3, uniqueItems: true, items: { type: 'string', enum: ['one', 'two'] } }; }, 'question choice cardinality'),
  responseCase('getRun', (b) => { b.question.response_schema.properties.test = { type: 'number', title: 'Test', minimum: 3, maximum: 2 }; }, 'inverted question number bounds'),
  responseCase('getRun', (b) => { b.messages.items[0].based_input_seq = 1; }, 'future message source'),
  responseCase('getRun', (b) => { b.messages.items[0].context_revision = 1; }, 'future message context'),
  responseCase('getRun', (b) => { b.messages.items[0].run_id = 'other'; }, 'foreign snapshot message'),
  responseCase('getRun', (b) => { b.budget.limits.max_attempts_per_step = b.budget.limits.max_model_attempts + 1; }, 'attempt budget relation'),
  responseCase('getRun', (b) => { b.budget.limits.max_output_tokens_per_attempt = b.budget.limits.max_total_tokens + 1; }, 'token budget relation'),
  responseCase('getRun', (b) => { b.validation_records = [validationRecord('other')]; }, 'foreign snapshot validation evidence'),
  responseCase('getCurrentValidation', (b) => { b.records = [validationRecord('other')]; }, 'foreign current validation evidence'),
  responseCase('getRun', (b) => { b.tools = [{ call_id: 'call_demo', tool_name: 'read_file', tool_version: 1, status: 'planned', context_revision: 1, based_input_seq: 0 }]; }, 'future tool context'),
  responseCase('getRun', (b) => {
    b.question = null;
    Object.assign(b.run, { status: 'running', blocking_question_id: null, blocking_approval_id: 'approval_demo' });
    b.approval = clone(fixtures.http.decideApproval.response.approval);
    b.tools = [{ call_id: 'call_demo', tool_name: 'read_file', tool_version: 1, status: 'planned', context_revision: 0, based_input_seq: 0 }];
  }, 'approval fixed tool identity'),
  responseCase('listArtifacts', (b) => { b.items[0].source_artifact_id = b.items[0].id; }, 'projection source identity'),
];

test('all semantic counterexamples are independently rejected by both implementations', () => {
  const expected = JSON.parse(execFileSync(python, [oracle], { ...options, input: JSON.stringify(semanticCases) }));
  semanticCases.forEach((entry, index) => {
    assert.equal(expected[index], false, entry.name);
    assert.throws(() => codec.validateResponse(entry.operation, entry.status, entry.body), BackendContractError, entry.name);
  });
});

test('published question schemas cannot trigger network reference resolution or unsafe schema extensions', () => {
  for (const addition of [{ $ref: 'https://example.com/private-schema' }, { pattern: '(a+)+$' }, { properties: { recursive: { $ref: '#' } } }]) {
    const body = clone(fixtures.events['question.requested']);
    Object.assign(body.payload.response_schema.properties.target_behavior, addition);
    assert.throws(() => codec.validateEvent(framing(body), body), BackendContractError);
  }
});

test('formal results require terminal status, current input/context and matching source identity', () => {
  const snapshot = clone(fixtures.http.getRun.response);
  snapshot.question = null;
  Object.assign(snapshot.run, { status: 'succeeded', blocking_question_id: null, result_message_id: 'message_demo', finished_at: '2026-12-05T00:01:00Z' });
  Object.assign(snapshot.messages.items[0], { status: 'final', usage_class: 'run_result' });
  codec.validateResponse('getRun', 200, snapshot);
  for (const mutate of [
    (b) => { b.messages.items[0].usage_class = 'process'; },
    (b) => { b.run.context_revision = b.inputs.context_revision = 1; },
    (b) => { b.run.cancel_requested_at = '2026-12-05T00:00:30Z'; },
    (b) => { b.run.received_input_seq = b.inputs.received_input_seq = 1; },
  ]) {
    const bad = clone(snapshot);
    mutate(bad);
    assert.throws(() => codec.validateResponse('getRun', 200, bad), BackendContractError);
  }
  const input = clone(fixtures.http.listInputs.response.items[0]);
  const withInput = clone(fixtures.http.getRun.response);
  withInput.question = null;
  Object.assign(withInput.run, { status: 'running', blocking_question_id: null, received_input_seq: 1 });
  Object.assign(withInput.inputs, { items: [input], received_input_seq: 1 });
  Object.assign(withInput.messages.items[0], { role: 'user', source_model_step_id: null, source_attempt_id: null, source_input_entry_id: input.id });
  assert.throws(() => codec.validateResponse('getRun', 200, withInput), BackendContractError);
  withInput.messages.items[0].id = input.message_id;
  codec.validateResponse('getRun', 200, withInput);
});

test('error current_run facts and storage health response remain subject to schema/invariants', () => {
  const body = errorBody();
  body.error.details.current_run = clone(fixtures.http.createRun.response);
  body.error.details.current_run.applied_input_seq = 1;
  assert.throws(() => codec.validateResponse('getRun', 409, body), BackendContractError);
  const health = { ...fixtures.http.getHealth.response, status: 'storage_fault', durable: false, admission_open: false };
  codec.validateResponse('getHealth', 503, health);
  assert.throws(() => codec.validateResponse('getHealth', 503, { ...health, admission_open: true }), BackendContractError);
});

test('frozen schemas reject raw projections, mixed versions, invalid dates and provider/profile mismatches', () => {
  for (const mutate of [
    (b) => { b.run.api_profile = 'deepseek.chat-completions.v1'; },
    (b) => { delete b.run.api_profile; },
    (b) => { b.run.created_at = '2026-12-05T00:00:00'; },
    (b) => { b.run.created_at = '2026-02-30T00:00:00Z'; },
    (b) => { b.messages.items[0].reasoning_content = 'private'; },
    (b) => { b.messages.items[0].source_attempt_id = null; },
    (b) => { b.run.graph_thread_id = 'private'; },
  ]) {
    const body = clone(fixtures.http.getRun.response);
    mutate(body);
    assert.throws(() => codec.validateResponse('getRun', 200, body), BackendContractError);
  }
  const page = clone(fixtures.http.listArtifacts.response);
  page.items[0].classification = 'restricted_raw';
  assert.throws(() => codec.validateResponse('listArtifacts', 200, page), BackendContractError);
});

test('event transition, Unicode, input revision and SSE identity invariants are enforced', () => {
  for (const [name, mutate] of [
    ['run.status_changed', (p) => { p.from = 'succeeded'; p.to = 'running'; }],
    ['message.delta', (p) => { p.end_offset += 1; }],
    ['message.finalized', (p) => { p.content_offset += 1; }],
    ['input.applied', (p) => { p.context_revision += 1; }],
    ['input.applied', (p) => { p.from_seq = p.to_seq + 1; }],
    ['question.requested', (p) => { p.run_id = 'other'; }],
  ]) {
    const body = clone(fixtures.events[name]);
    mutate(body.payload);
    assert.throws(() => codec.validateEvent(framing(body), body), BackendContractError);
  }
  const body = fixtures.events['run.created'];
  assert.throws(() => codec.validateEvent({ ...framing(body), id: 'other:18' }, body), { code: 'SSE_IDENTITY_MISMATCH' });
  assert.throws(() => codec.validateEvent({ ...framing(body), event: 'run.finished' }, body), { code: 'SSE_IDENTITY_MISMATCH' });
});

test('cross-language corpus preserves request/response/event acceptance across frozen variants', () => {
  const corpus = [];
  for (const [operation, fixture] of Object.entries(fixtures.http)) {
    const request = requestFor(operation, fixture);
    corpus.push({ kind: 'request', request });
    if (request.body) corpus.push({ kind: 'request', request: { ...request, body: { ...request.body, server_owned: true } } });
    if (request.id) corpus.push({ kind: 'request', request: { ...request, id: '../foreign' } });
    if (operation !== 'streamRunEvents') {
      corpus.push({ kind: 'response', operation, status: fixture.status, body: fixture.response });
      corpus.push({ kind: 'response', operation, status: fixture.status, body: { ...fixture.response, unexpected: true } });
    }
    for (const status of [199, 204, 299, 401, 403, 409, 410, 422, 500, 503]) corpus.push({ kind: 'response', operation, status, body: errorBody() });
  }
  for (const event of Object.values(fixtures.events)) {
    corpus.push({ kind: 'event', frame: framing(event), body: event });
    for (const changes of [{ schema_version: 1 }, { seq: 0 }, { occurred_at: '2026-12-05' }, { payload: { ...event.payload, unexpected: true } }]) {
      const body = { ...event, ...changes };
      corpus.push({ kind: 'event', frame: framing(body), body });
    }
  }
  const expected = JSON.parse(execFileSync(python, [oracle], { ...options, input: JSON.stringify(corpus) }));
  const accepted = (entry) => {
    try {
      if (entry.kind === 'request') codec.validateRequest(entry.request);
      else if (entry.kind === 'response') codec.validateResponse(entry.operation, entry.status, entry.body);
      else codec.validateEvent(entry.frame, entry.body);
      return true;
    } catch (error) { if (!(error instanceof BackendContractError)) throw error; return false; }
  };
  assert.equal(corpus.length > 350, true);
  corpus.forEach((entry, index) => assert.equal(accepted(entry), expected[index], `Corpus case ${index}: ${entry.kind} ${entry.operation ?? entry.request?.operation ?? entry.body.type}`));
});

test('real transport can use production codec and rejects malformed backend facts before delivery', async () => {
  const binding = { host: '127.0.0.1', port: 45123, token: 'test-only-startup-secret-0000000000000000' };
  const client = new BackendHttpTransport(binding, codec, { fetch: async () => new Response(JSON.stringify(fixtures.http.getRun.response), { headers: { 'Content-Type': 'application/json' } }) });
  const response = await client.request({ operation: 'getRun', id: 'run_demo' });
  assert.deepEqual(response.body, fixtures.http.getRun.response);
  const body = clone(fixtures.events['message.delta']);
  body.payload.end_offset += 1;
  const stream = new BackendHttpTransport(binding, codec, { fetch: async () => new Response(`id: ${body.run_id}:${body.seq}\nevent: ${body.type}\ndata: ${JSON.stringify(body)}\n\n`, { headers: { 'Content-Type': 'text/event-stream' } }) });
  await assert.rejects(stream.streamEvents({ operation: 'streamRunEvents', id: 'run_demo', afterSequence: 17 }, () => assert.fail()), { code: 'BACKEND_INVALID_RESPONSE' });
});
