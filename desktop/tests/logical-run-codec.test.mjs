import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { LogicalRunCodec, LogicalRunError, LOGICAL_RUN_MAX_REQUEST_BYTES } from '../dist/electron/main/backend/logicalRunCodec.js';
import { logicalRunSourceHashes } from '../dist/electron/main/backend/logicalRunContracts.generated.js';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';
import { GenerationCodec } from '../dist/electron/main/backend/generationCodec.js';

const desktop = path.dirname(path.dirname(fileURLToPath(import.meta.url))), root = path.dirname(desktop);
const candidate = path.join(root, '.venv-contracts', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python');
const oracle = path.join(desktop, 'tests/logical-run-codec-reference.py');
const options = { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }, maxBuffer: 16 * 1024 * 1024 };
const fixture = JSON.parse(execFileSync(python, [oracle, '--fixtures'], options));
const request = () => structuredClone(fixture.request), codec = new LogicalRunCodec();
const decode = (text) => codec.decode(Buffer.from(text));
const invalid = (call) => assert.throws(call, { code: 'LOGICAL_RUN_REQUEST_INVALID' });

test('bundle pins released request semantics and all frozen model/text dependencies', async () => {
  execFileSync(process.execPath, [path.join(desktop, 'scripts/generate-logical-run-contracts.mjs'), '--check'], { cwd: desktop });
  assert.deepEqual(Object.keys(logicalRunSourceHashes), ['contracts/schemas/logical-run-v1/run.schema.json', 'contracts/logical_run_v1.py',
    'contracts/schemas/v2/api.schema.json', 'contracts/schemas/v2/common.schema.json', 'contracts/schemas/common.schema.json', 'contracts/validation.py']);
  for (const [source, expected] of Object.entries(logicalRunSourceHashes)) {
    const text = (await readFile(path.join(root, source), 'utf8')).replaceAll('\r\n', '\n');
    assert.equal(createHash('sha256').update(text).digest('hex'), expected, source);
  }
  assert.equal(LOGICAL_RUN_MAX_REQUEST_BYTES, fixture.maximum);
});

test('exact model/configuration, original text and source order survive immutable round trips', () => {
  for (const [provider, api] of [['openai', 'openai.responses.v1'], ['deepseek', 'deepseek.chat-completions.v1']]) {
    for (const count of [1, 4, Number.MAX_SAFE_INTEGER]) {
      const value = request();
      Object.assign(value.model, { provider_id: provider, api_profile: api });
      value.execution_limits.max_loops = count;
      const before = structuredClone(value), bytes = codec.encode(value), decoded = codec.decode(bytes);
      assert.deepEqual(decoded, before); assert.deepEqual(value, before);
      assert.deepEqual(codec.encode(decoded), bytes);
      for (const item of [decoded, decoded.model, decoded.execution_limits, decoded.source_message_ids]) assert.ok(Object.isFrozen(item));
    }
  }
  const absent = request(); delete absent.source_message_ids;
  assert.equal(Object.hasOwn(codec.decode(codec.encode(absent)), 'source_message_ids'), false);
  const empty = request(); empty.source_message_ids = [];
  assert.deepEqual(codec.decode(codec.encode(empty)).source_message_ids, []);
  const maximumText = request(); maximumText.text = '\u0001'.repeat(16_384);
  maximumText.source_message_ids = Array.from({ length: 100 }, (_, i) => `source_${i}${'a'.repeat(100)}`);
  assert.deepEqual(codec.decode(codec.encode(maximumText)), maximumText);
});

test('integer spelling and selected provider pair cannot be coerced or inferred', () => {
  const original = JSON.stringify(request());
  for (const literal of ['0', '-1', '4.0', '4e0', '4E+0', '4.0000000000000001', '9007199254740992', 'true', 'null', '"4"']) {
    invalid(() => decode(original.replace('"max_loops":4', `"max_loops":${literal}`)));
  }
  invalid(() => decode(original.replace('"max_loops":4', '"max_loo\\u0070s":4.0')));
  for (const value of [null, undefined, 0, -1, true, '4', 1.5, Number.MAX_SAFE_INTEGER + 1, NaN, Infinity, 4n]) {
    const body = request(); body.execution_limits.max_loops = value; invalid(() => codec.encode(body));
  }
  for (const model of [{ ...request().model, api_profile: 'deepseek.chat-completions.v1' },
    { ...request().model, provider_id: 'gemini' }, { provider_id: 'openai', api_profile: 'openai.responses.v1', model_id: 'original' }]) {
    invalid(() => codec.encode({ ...request(), model }));
  }
});

test('original UTF8 byte ceiling includes whitespace and rejects malformed encodings', () => {
  const body = codec.encode(request()), padded = Buffer.concat([body, Buffer.alloc(LOGICAL_RUN_MAX_REQUEST_BYTES - body.length, 32)]);
  assert.deepEqual(codec.decode(padded), request());
  for (const bytes of [Buffer.concat([padded, Buffer.from(' ')]), Buffer.alloc(0), Buffer.from([0xff]),
    Buffer.from([0xf0, 0x9f]), new Uint8Array([0xc0, 0xaf]), null, '{}']) invalid(() => codec.decode(bytes));
});

test('strict shape and errors retain no rejected data and invoke no property getters', () => {
  const marker = 'FAKE_REJECTED_CREDENTIAL';
  const original = JSON.stringify(request());
  const raw = ['{} {}', 'null', '[]', '\ufeff{}', '{"x":NaN}', '{"x":"\\ud800"}', '{"x":1,}', '{/*x*/}',
    '['.repeat(66) + ']'.repeat(66), original.slice(0, -1) + `,"text":"${marker}"}`,
    original.replace('"max_loops":4', '"max_loops":4,"max_loo\\u0070s":4')];
  for (const text of raw) assert.throws(() => decode(text), (error) => {
    assert.ok(error instanceof LogicalRunError); assert.equal(error.code, 'LOGICAL_RUN_REQUEST_INVALID');
    assert.equal(error.cause, undefined); assert.equal(error.stack.includes(marker), false); return true;
  });
  let calls = 0;
  const getter = Object.defineProperty(request(), 'text', { enumerable: true, get() { calls++; return marker; } });
  const cycle = {}; cycle.self = cycle;
  for (const body of [getter, cycle, Object.defineProperty(request(), 'hidden', { value: marker }),
    { ...request(), [Symbol('hidden')]: marker }, Object.assign(Object.create({ inherited: marker }), request())]) invalid(() => codec.encode(body));
  assert.equal(calls, 0);
  for (const field of ['budget', 'deadline_at', 'secret', 'profile', 'graph_id', 'tool_catalog']) invalid(() => codec.encode({ ...request(), [field]: marker }));
});

test('Python and TypeScript agree on limits, selections, sources, text and canonical bytes', () => {
  const cases = [], add = (value) => cases.push(JSON.stringify(value));
  for (const field of Object.keys(request())) { const value = request(); delete value[field]; add(value); }
  for (const limit of [0, 1, 4, -1, true, false, null, '1', 1.5, Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER + 1]) {
    const value = request(); value.execution_limits.max_loops = limit; add(value);
  }
  for (const literal of ['4.0', '4e0', '4E+0', '4.0000000000000001', '1e400', '1e-400']) cases.push(JSON.stringify(request()).replace('"max_loops":4', `"max_loops":${literal}`));
  for (const provider of ['openai', 'deepseek', 'gemini', '', null]) {
    for (const api of ['openai.responses.v1', 'deepseek.chat-completions.v1', '', null]) {
      const value = request(); Object.assign(value.model, { provider_id: provider, api_profile: api }); add(value);
    }
  }
  for (const field of ['model_id', 'configuration_ref']) {
    for (const entry of ['', null, true, 1, 'original', 'a'.repeat(128), 'a'.repeat(129), 'invalid/id']) {
      const value = request(); value.model[field] = entry; add(value);
    }
  }
  for (const sources of [[], null, ['second', 'first'], ['same', 'same'], [null], ['invalid/id'],
    Array.from({ length: 100 }, (_, i) => `source_${i}`), Array.from({ length: 101 }, (_, i) => `source_${i}`)]) add({ ...request(), source_message_ids: sources });
  for (const text of ['', ' ', 'Read A\u{1f680}e\u0301', '\ud800', 'a'.repeat(16_384), 'a'.repeat(16_385), '\u{1f680}'.repeat(16_384), '\u0001'.repeat(16_384)]) add({ ...request(), text });
  for (const field of ['contract_version', 'execution_mode']) for (const value of ['', null, true, 'legacy']) add({ ...request(), [field]: value });
  for (const value of [{ mode: 'loop_only.v1' }, { max_loops: 1 }, { mode: 'budget.v1', max_loops: 1 },
    { mode: 'loop_only.v1', max_loops: 1, max_attempts_per_step: 100 }]) add({ ...request(), execution_limits: value });
  for (const field of ['budget', 'deadline_at', 'secret', 'graph_id', 'tool_catalog']) add({ ...request(), [field]: 'fake' });
  for (const text of ['{} {}', '{"x":1,"x":2}', '{"x":1,}', '\ufeff{}', '{"x":"\\ud800"}', '{"x":NaN}']) cases.push(text);
  const expected = JSON.parse(execFileSync(python, [oracle, '--cases'], { ...options, input: JSON.stringify(cases) }));
  const actual = cases.map((text) => {
    try { const value = decode(text); return { accepted: true, value, canonical: codec.encode(value).toString('utf8') }; }
    catch { return { accepted: false }; }
  });
  assert.deepEqual(actual, expected); assert.ok(cases.length >= 90);
});

test('legacy creation and generation envelopes remain mutually exclusive with the logical request', () => {
  const old = new FrozenV2BackendContractCodec(), generation = new GenerationCodec(), logical = request();
  const legacy = { text: logical.text, execution_mode: 'controlled_local', model: logical.model,
    source_message_ids: logical.source_message_ids, budget: { max_model_attempts: 5, max_attempts_per_step: 2,
      max_total_tokens: 5000, max_output_tokens_per_attempt: 1000, max_active_seconds: 60, deadline_seconds: 120, max_graph_steps: 20 } };
  const original = { operation: 'createRun', id: 'session_one', idempotencyKey: 'original', body: legacy };
  old.validateRequest(original);
  assert.throws(() => old.validateRequest({ ...original, body: logical }));
  invalid(() => codec.encode(legacy));
  const envelope = { instance_id: 'instance', session_id: 'session_one', idempotency_key: 'original', confirmation_scope: 'document', request: legacy };
  generation.validate('PrepareRequest', envelope);
  assert.throws(() => generation.validate('PrepareRequest', { ...envelope, request: logical }));
  invalid(() => codec.encode({ ...envelope, request: logical }));
});
