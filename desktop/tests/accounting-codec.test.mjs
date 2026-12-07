import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { AccountingCodec, AccountingError, ACCOUNTING_MAX_DOCUMENT_BYTES,
  ACCOUNTING_MAX_EVENT_BYTES } from '../dist/electron/main/backend/accountingCodec.js';
import { accountingSourceHashes } from '../dist/electron/main/backend/accountingContracts.generated.js';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';

const desktop = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const root = path.dirname(desktop);
const candidate = path.join(root, '.venv-contracts', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python');
const oracle = path.join(desktop, 'tests/accounting-codec-reference.py');
const options = { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }, maxBuffer: 16 * 1024 * 1024 };
const fixtures = JSON.parse(execFileSync(python, [oracle, '--fixtures'], options));
const codec = new AccountingCodec();
const invalid = (call) => assert.throws(call, { code: 'ACCOUNTING_INVALID_DOCUMENT' });
const accounting = () => structuredClone(fixtures.RunAccounting);
const event = () => structuredClone(fixtures.AccountingEvent);
const decode = (kind, document) => codec.decode(kind, Buffer.from(document));

test('bundle pins both released schemas, Python semantics and common dependencies', async () => {
  execFileSync(process.execPath, [path.join(desktop, 'scripts/generate-accounting-contracts.mjs'), '--check'], { cwd: desktop });
  assert.deepEqual(Object.keys(accountingSourceHashes), ['contracts/schemas/run-accounting-v1/accounting.schema.json',
    'contracts/schemas/accounting-events-v1/events.schema.json', 'contracts/run_accounting_v1.py',
    'contracts/accounting_events_v1.py', 'contracts/schemas/common.schema.json', 'contracts/schemas/v2/common.schema.json', 'contracts/validation.py']);
  for (const [source, expected] of Object.entries(accountingSourceHashes)) {
    const text = (await readFile(path.join(root, source), 'utf8')).replaceAll('\r\n', '\n');
    assert.equal(createHash('sha256').update(text).digest('hex'), expected, source);
  }
});

test('official documents preserve separate logical steps, attempts, usage and fractional time', () => {
  for (const [kind, value] of Object.entries(fixtures)) {
    const before = structuredClone(value), encoded = codec.encode(kind, value);
    const decoded = codec.decode(kind, encoded);
    assert.deepEqual(decoded, before);
    assert.deepEqual(value, before);
    assert.deepEqual(codec.encode(kind, decoded), encoded);
    const facts = kind === 'RunAccounting' ? decoded : decoded.payload;
    assert.equal(facts.consumed.logical_steps, 2);
    assert.equal(facts.consumed.model_attempts, 101);
    assert.equal(facts.consumed.active_seconds, 3600.125);
    assert.equal(facts.reserved.active_seconds, 5.25);
    for (const object of [decoded, facts, facts.limits, facts.consumed, facts.reserved]) assert.ok(Object.isFrozen(object));
  }
  for (const quality of ['measured', 'estimated', 'unknown']) {
    const value = accounting(); value.measurement_quality = quality;
    assert.equal(codec.decode('RunAccounting', codec.encode('RunAccounting', value)).measurement_quality, quality);
  }
});

test('exact counter boundaries and identity are enforced without inferred budget limits', () => {
  const value = accounting(); value.limits.max_loops = Number.MAX_SAFE_INTEGER;
  for (const key of ['logical_steps', 'model_attempts', 'tokens', 'graph_steps']) value.consumed[key] = Number.MAX_SAFE_INTEGER;
  value.reserved.tokens = Number.MAX_SAFE_INTEGER;
  assert.deepEqual(codec.decode('RunAccounting', codec.encode('RunAccounting', value)), value);
  for (const key of Object.keys(value.consumed)) value.consumed[key] = 0;
  for (const key of Object.keys(value.reserved)) value.reserved[key] = 0;
  codec.validate('RunAccounting', value);
  const over = accounting(); over.consumed.logical_steps = over.limits.max_loops + 1;
  invalid(() => codec.validate('RunAccounting', over));
  const foreign = event(); foreign.payload.run_id = 'foreign';
  invalid(() => codec.validate('AccountingEvent', foreign));
  const huge = event(); huge.seq = huge.run_version = Number.MAX_SAFE_INTEGER;
  codec.validate('AccountingEvent', huge);
});

test('wire integer syntax is exact at nested counters and event metadata while seconds allow exponents', () => {
  for (const [kind, value] of Object.entries(fixtures)) {
    const original = JSON.stringify(value);
    for (const spelling of ['2.0', '2e0', '2E+0', '2.0000000000000001', '9007199254740992']) {
      invalid(() => decode(kind, original.replace('"logical_steps":2', `"logical_steps":${spelling}`)));
    }
    for (const spelling of ['0.125', '1.0', '1e-9', '3.6e3', '9007199254740991']) {
      const decoded = decode(kind, original.replace('"active_seconds":3600.125', `"active_seconds":${spelling}`));
      assert.equal((kind === 'RunAccounting' ? decoded : decoded.payload).consumed.active_seconds, Number(spelling));
    }
  }
  for (const field of ['schema_version', 'seq', 'run_version']) {
    const value = event(), n = value[field];
    for (const spelling of [`${n}.0`, `${n}e0`]) invalid(() => decode('AccountingEvent', JSON.stringify(value).replace(`"${field}":${n}`, `"${field}":${spelling}`)));
  }
  const escaped = JSON.stringify(accounting()).replace('"logical_steps":2', '"logical_ste\\u0070s":2.0');
  invalid(() => decode('RunAccounting', escaped));
});

test('whole-document UTF8 byte limits include whitespace and reject malformed bytes', () => {
  for (const [kind, maximum] of [['RunAccounting', ACCOUNTING_MAX_DOCUMENT_BYTES], ['AccountingEvent', ACCOUNTING_MAX_EVENT_BYTES]]) {
    const body = codec.encode(kind, fixtures[kind]);
    const padded = Buffer.concat([body, Buffer.alloc(maximum - body.length, 32)]);
    assert.deepEqual(codec.decode(kind, padded), fixtures[kind]);
    invalid(() => codec.decode(kind, Buffer.concat([padded, Buffer.from(' ')])));
    for (const bytes of [Buffer.alloc(0), Buffer.from([0xff]), Buffer.from([0xf0, 0x9f]), new Uint8Array([0xc0, 0xaf]), null, '{}']) {
      invalid(() => codec.decode(kind, bytes));
    }
  }
});

test('strict JSON rejects ambiguity and rounding; object validation never invokes getters or echoes rejected values', () => {
  const marker = 'FAKE_REJECTED_DATA';
  const original = JSON.stringify(accounting());
  const texts = ['{"secret":"' + marker + '","secret":"second"}', '{} {}', '[]', '\ufeff{}', '{"x":NaN}',
    original.slice(0, -1) + ',"run_\\u0069d":"original"}', '{"x":"\\ud800"}', '{"x":1,}', '{/*x*/}',
    '['.repeat(66) + ']'.repeat(66)];
  for (const number of ['1e400', '1e-400', '0.123456789012345678901', '9007199254740990.5']) {
    texts.push(original.replace('"active_seconds":3600.125', `"active_seconds":${number}`));
  }
  for (const text of texts) assert.throws(() => decode('RunAccounting', text), (error) => {
    assert.ok(error instanceof AccountingError); assert.equal(error.code, 'ACCOUNTING_INVALID_DOCUMENT');
    assert.equal(error.cause, undefined); assert.equal(error.stack.includes(marker), false); return true;
  });
  let reads = 0;
  const accessor = Object.defineProperty(accounting(), 'run_id', { enumerable: true, get() { reads += 1; return marker; } });
  const cycle = {}; cycle.self = cycle;
  const hidden = Object.defineProperty(accounting(), 'secret', { value: marker });
  for (const value of [accessor, hidden, cycle, new Date(), { ...accounting(), [Symbol('secret')]: marker },
    Object.assign(Object.create({ inherited: marker }), accounting())]) invalid(() => codec.encode('RunAccounting', value));
  assert.equal(reads, 0);
  for (const kind of ['AppendAccountingEvents', 'unknown', '__proto__', null, []]) invalid(() => codec.decode(kind, Buffer.from('{}')));
});

test('Python and TypeScript agree on published shapes, integer spelling, limits and event identities', () => {
  const cases = [], add = (kind, value) => cases.push({ kind, document: JSON.stringify(value) });
  for (const [kind, value] of Object.entries(fixtures)) {
    add(kind, value); add(kind, { ...value, budget: {} });
    for (const key of Object.keys(value)) { const missing = structuredClone(value); delete missing[key]; add(kind, missing); }
    for (const number of ['1.0', '1e0', 'true', '"1"', '-1', '9007199254740992']) {
      cases.push({ kind, document: JSON.stringify(value).replace('"logical_steps":2', `"logical_steps":${number}`) });
    }
    for (const number of ['0', '0.125', '1.0', '1e-9', '3.6e3', '-1', 'true', 'null', '"1"', '9007199254740992']) {
      cases.push({ kind, document: JSON.stringify(value).replace('"active_seconds":3600.125', `"active_seconds":${number}`) });
    }
  }
  for (const [parent, keys] of [['limits', ['max_loops']], ['consumed', ['logical_steps', 'model_attempts', 'tokens', 'graph_steps']], ['reserved', ['tokens']]]) {
    for (const key of keys) for (const number of [0, 1, -1, true, null, 1.5, '1', Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER + 1]) {
      const value = accounting(); value[parent][key] = number; add('RunAccounting', value);
      add('AccountingEvent', { ...event(), payload: value });
    }
  }
  for (const field of ['schema_version', 'seq', 'run_version']) {
    for (const value of [0, 1, 3, true, 1.5, null, Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER + 1]) add('AccountingEvent', { ...event(), [field]: value });
    const value = event();
    cases.push({ kind: 'AccountingEvent', document: JSON.stringify(value).replace(`"${field}":${value[field]}`, `"${field}":${value[field]}.0`) });
  }
  for (const value of ['', 'foreign', 'invalid/id', 'x'.repeat(129)]) add('AccountingEvent', { ...event(), run_id: value });
  for (const value of ['measured', 'estimated', 'unknown', 'exact', null]) add('RunAccounting', { ...accounting(), measurement_quality: value });
  for (const value of ['2026-12-08T00:00:00Z', '2026-12-08T00:00:00.125+08:00', 'not-a-time', '2026-13-08T00:00:00Z']) add('AccountingEvent', { ...event(), occurred_at: value });
  for (const document of ['{} {}', '{"x":1,"x":2}', '{"x":1,}', '\ufeff{}', '{"x":"\\ud800"}', '{"x":NaN}']) cases.push({ kind: 'RunAccounting', document });
  const expected = JSON.parse(execFileSync(python, [oracle, '--cases'], { ...options, input: JSON.stringify(cases) }));
  const actual = cases.map(({ kind, document }) => {
    try { return { accepted: true, value: decode(kind, document) }; } catch { return { accepted: false }; }
  });
  assert.deepEqual(actual, expected);
  assert.ok(cases.length > 200);
});

test('accounting and old budget/event contracts remain separate in both directions', () => {
  const old = new FrozenV2BackendContractCodec(), value = event();
  assert.throws(() => old.validateEvent({ id: `${value.run_id}:${value.seq}`, event: value.type, data: JSON.stringify(value) }, value));
  const legacy = { ...value, schema_version: 2, type: 'run.created', payload: { session_id: 'session', workspace_id: 'workspace',
    status: 'queued', execution_mode: 'controlled_local', provider_id: 'openai', model_id: 'original', api_profile: 'openai.responses.v1' } };
  old.validateEvent({ id: `${legacy.run_id}:${legacy.seq}`, event: legacy.type, data: JSON.stringify(legacy) }, legacy);
  invalid(() => codec.encode('AccountingEvent', legacy));
  invalid(() => codec.encode('RunAccounting', { ...accounting(), deadline_at: null }));
  invalid(() => codec.encode('RunAccounting', { ...accounting(), limits: { mode: 'budget.v1', max_loops: 3 } }));
});
