import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { GenerationCodec, GenerationError, GENERATION_CAPABILITY, GENERATION_MAX_REQUEST_BYTES,
  GENERATION_MAX_RESPONSE_BYTES } from '../dist/electron/main/backend/generationCodec.js';
import { generationSourceHashes } from '../dist/electron/main/backend/generationContracts.generated.js';
import { documents, intent, prepareRequest, prepared, run, status } from './generation-fixtures.mjs';

const desktop = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const root = path.dirname(desktop);
const candidate = path.join(root, '.venv-contracts', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python');
const oracle = path.join(desktop, 'tests/generation-codec-reference.py');
const options = { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' },
  maxBuffer: 16 * 1024 * 1024 };
const codec = new GenerationCodec();
const decode = (kind, document) => codec.decode(kind, Buffer.from(document));
const invalid = (call) => assert.throws(call, { code: 'GENERATION_INVALID_DOCUMENT' });

test('generation source bundle tracks the released domain and additional local references', async () => {
  assert.equal(GENERATION_CAPABILITY, 'desktop-generation.v1');
  assert.equal(GENERATION_MAX_REQUEST_BYTES, 16384);
  assert.equal(GENERATION_MAX_RESPONSE_BYTES, 262144);
  execFileSync(process.execPath, [path.join(desktop, 'scripts/generate-generation-contracts.mjs'), '--check'], { cwd: desktop });
  assert.deepEqual(Object.keys(generationSourceHashes), ['contracts/schemas/desktop-generation-v1/generation.schema.json',
    'contracts/schemas/tools-v2/tools.schema.json', 'contracts/desktop_generation_v1.py', 'contracts/validation.py']);
  for (const [source, expected] of Object.entries(generationSourceHashes)) {
    const text = (await readFile(path.join(root, source), 'utf8')).replaceAll('\r\n', '\n');
    assert.equal(createHash('sha256').update(text).digest('hex'), expected, source);
  }
});

test('all eight released documents and both Providers roundtrip without mutation or extra authority', () => {
  const reference = JSON.parse(execFileSync(python, [oracle, '--fixtures'], options));
  assert.deepEqual(documents(), reference.documents);
  assert.deepEqual(prepared('deepseek'), reference.deepseek);
  assert.notEqual(intent().instance_id, prepareRequest().instance_id);
  for (const [kind, value] of [...Object.entries(reference.documents), ['PreparedGeneration', reference.deepseek]]) {
    const before = structuredClone(value);
    codec.validate(kind, value);
    const result = codec.decode(kind, codec.encode(kind, value));
    assert.deepEqual(value, before);
    assert.deepEqual(result, value);
    assert.ok(Object.isFrozen(result));
    if ('intent' in result) assert.ok(Object.isFrozen(result.intent));
  }
});

test('native summary bindings reject profile, original request, source order and status substitutions', () => {
  const mutations = [
    (v) => { v.provider_binding.config_version += 1; },
    (v) => { v.provider_binding.config_id = 'other'; },
    (v) => { v.model_profile.model_id = 'other'; },
    (v) => { v.model_profile.provider_id = 'deepseek'; v.model_profile.api_profile = 'deepseek.chat-completions.v1'; },
    (v) => { v.request.model.configuration_ref = 'other'; },
    (v) => { v.status.intent.sha256 = 'f'.repeat(64); },
    (v) => { v.status.instance_id = 'other'; },
    (v) => { v.execution_mode = 'isolated_container'; },
    (v) => { v.sources[0].id = 'other'; },
    (v) => { v.sources.push({ id: 'other', version: 1, content_hash: 'f'.repeat(64) }); },
    (v) => { v.provider_binding.purpose = 'probe'; },
    (v) => { v.provider_binding.trusted_local_development = true; },
  ];
  for (const mutate of mutations) { const value = prepared(); mutate(value); invalid(() => codec.validate('PreparedGeneration', value)); }
  const value = prepared();
  value.sources.push({ id: 'other', version: 1, content_hash: 'f'.repeat(64) });
  value.request.source_message_ids.push('other');
  codec.validate('PreparedGeneration', value);
  value.sources.reverse();
  invalid(() => codec.validate('PreparedGeneration', value));
});

test('Run receipt validation retains frozen invariants without deriving cross-layer status implications', () => {
  const value = { ...status(), state: 'consumed', run: run() };
  codec.validate('GenerationStatus', value);
  for (const state of ['prepared', 'revoked']) invalid(() => codec.validate('GenerationStatus', { ...value, state }));
  invalid(() => codec.validate('GenerationStatus', { ...value, run: null }));
  invalid(() => codec.validate('GenerationStatus', { ...value, run: { ...run(), applied_input_seq: 2 } }));
  invalid(() => codec.validate('GenerationStatus', { ...value, run: { ...run(), status: 'succeeded',
    finished_at: '2026-12-07T00:01:00Z', result_message_id: 'message_result' } }));
  for (const worker_state of ['not_received', 'running', 'finished', 'unavailable']) {
    for (const execution of ['not_started', 'starting', 'started', 'failed', 'unavailable']) {
      codec.validate('GenerationStatus', { ...value, worker_state, execution, expired: true, confirmable: false,
        credential_state: 'unavailable', authorization: 'revoked', operation_pending: true });
    }
  }
});

test('actual UTF-8 bytes, escaping and request envelope limits are enforced without truncation', () => {
  const request = prepareRequest();
  request.request.text = '';
  // Text is nonempty; calculate the extra ASCII bytes from a valid one-byte text.
  request.request.text = 'x';
  const initial = codec.encode('PrepareRequest', request).length;
  request.request.text = 'x'.repeat(1 + GENERATION_MAX_REQUEST_BYTES - initial);
  assert.equal(codec.encode('PrepareRequest', request).length, GENERATION_MAX_REQUEST_BYTES);
  request.request.text += 'x';
  invalid(() => codec.encode('PrepareRequest', request));
  const confirmed = documents().ConfirmRequest;
  confirmed.secret = '\\'.repeat(4096);
  assert.equal(codec.decode('ConfirmRequest', codec.encode('ConfirmRequest', confirmed)).secret.length, 4096);
  for (const secret of ['', 'x'.repeat(4097), ' space', 'line\n', '\u007f', '\u4e2d']) {
    invalid(() => codec.encode('ConfirmRequest', { ...confirmed, secret }));
  }
  const body = codec.encode('PreparedGeneration', prepared());
  const padded = Buffer.concat([body, Buffer.alloc(GENERATION_MAX_RESPONSE_BYTES - body.length, 32)]);
  assert.deepEqual(codec.decode('PreparedGeneration', padded), prepared());
  invalid(() => codec.decode('PreparedGeneration', Buffer.concat([padded, Buffer.from(' ')])));
});

test('ambiguous JSON, unsafe numbers and UTF-8 failures produce only fixed errors', () => {
  const marker = 'FAKE_SENSITIVE_MARKER';
  const cases = ['{"secret":"' + marker + '","secret":"second"}',
    '{"secret":"' + marker + '","secr\\u0065t":"second"}', '{} trailing', '{/* comment */}',
    '{"x":NaN}', '{"x":Infinity}', '{"x":1,}', '{"x":"\\ud800"}', '\ufeff{}',
    '['.repeat(66) + ']'.repeat(66), JSON.stringify(status()).replace('"observation_id":1', '"observation_id":1.0'),
    JSON.stringify(status()).replace('"observation_id":1', '"observation_id":1e0'),
    JSON.stringify(status()).replace('"observation_id":1', '"observation_id":9007199254740992')];
  for (const document of [...cases.map((text) => Buffer.from(text)), Buffer.from([0xff]), Buffer.from([0xf0, 0x9f])]) {
    assert.throws(() => codec.decode('GenerationStatus', document), (error) => {
      assert.ok(error instanceof GenerationError);
      assert.equal(error.code, 'GENERATION_INVALID_DOCUMENT');
      assert.equal(error.cause, undefined);
      assert.equal(error.stack.includes(marker), false);
      assert.equal(JSON.stringify(error).includes(marker), false);
      return true;
    });
  }
  for (const kind of ['Unknown', '__proto__', null, []]) invalid(() => codec.decode(kind, Buffer.from('{}')));
});

test('decoded input validation cannot invoke getters, coerce values or accept hidden fields', () => {
  let reads = 0;
  const accessor = Object.defineProperty({}, 'secret', { enumerable: true, get() { reads += 1; return 'FAKE_PRIVATE'; } });
  const cycle = {}; cycle.self = cycle;
  const hidden = Object.defineProperty(documents().ConfirmRequest, 'private', { value: 'FAKE_PRIVATE' });
  const inherited = Object.assign(Object.create({ surprise: 1 }), documents().ConfirmRequest);
  for (const value of [accessor, cycle, hidden, inherited, [], new Date(), { ...documents().ConfirmRequest, secret: undefined },
    { ...documents().ConfirmRequest, [Symbol('private')]: 'FAKE_PRIVATE' }]) invalid(() => codec.encode('ConfirmRequest', value));
  assert.equal(reads, 0);
  for (const value of [true, '1', 1.5, NaN, Infinity]) invalid(() => codec.validate('GenerationStatus', { ...status(), observation_id: value }));
});

test('Python and TypeScript agree on stable positive and negative wire documents', () => {
  const cases = [];
  const add = (kind, value) => cases.push({ kind, document: JSON.stringify(value) });
  for (const [kind, value] of Object.entries(documents())) {
    add(kind, value);
    add(kind, { ...value, unauthorized: 'FAKE_SENSITIVE_MARKER' });
    for (const key of Object.keys(value)) { const missing = structuredClone(value); delete missing[key]; add(kind, missing); }
  }
  add('PreparedGeneration', prepared('deepseek'));
  for (const field of ['instance_id', 'intent_id', 'sha256', 'confirmation_scope']) {
    for (const bad of ['', 'bad value', 1, true, null]) add('IntentReference', { ...intent(), [field]: bad });
  }
  for (const field of ['provider_binding', 'model_profile']) {
    for (const config_version of [true, 0, 2, 1.5, Number.MAX_SAFE_INTEGER]) {
      const value = prepared(); value[field].config_version = config_version; add('PreparedGeneration', value);
    }
  }
  for (const secret of ['!', 'z'.repeat(4096), '\\'.repeat(4096), '"'.repeat(4096), '', 'x'.repeat(4097), ' a', 'a\n', '\u4e2d', '\u0000']) {
    add('ConfirmRequest', { ...documents().ConfirmRequest, secret });
  }
  for (const state of ['prepared', 'consumed', 'revoked']) for (const receipt of [null, run(), { ...run(), applied_input_seq: 2 }]) {
    add('GenerationStatus', { ...status(), state, run: receipt });
  }
  for (const replacement of ['1.0', '1e0', '1e400', '9007199254740992', '-1', 'true']) {
    cases.push({ kind: 'GenerationStatus', document: JSON.stringify(status()).replace('"observation_id":1', `"observation_id":${replacement}`) });
  }
  for (const document of ['{} {}', '{"x":1,"x":2}', '{"x":1,}', '\ufeff{}', '{"secret":"\\ud800"}', '{"secret":NaN}']) {
    cases.push({ kind: 'ConfirmRequest', document });
  }
  const expected = JSON.parse(execFileSync(python, [oracle, '--cases'], { ...options, input: JSON.stringify(cases) }));
  const actual = cases.map(({ kind, document }) => {
    try { const value = decode(kind, document); return { accepted: true, canonical: codec.encode(kind, value).toString('utf8') }; }
    catch { return { accepted: false }; }
  });
  assert.deepEqual(actual, expected);
  assert.equal(cases.length, 135);
});
