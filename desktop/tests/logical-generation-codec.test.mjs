import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { GenerationCodec, LogicalGenerationCodec, LOGICAL_GENERATION_CAPABILITY,
  GENERATION_MAX_REQUEST_BYTES, GENERATION_MAX_RESPONSE_BYTES } from '../dist/electron/main/backend/generationCodec.js';
import { logicalGenerationSourceHashes } from '../dist/electron/main/backend/logicalGenerationContracts.generated.js';
import { documents } from './logical-generation-fixtures.mjs';
import { documents as legacy, run } from './generation-fixtures.mjs';

const desktop = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const root = path.dirname(desktop);
const candidate = path.join(root, '.venv-contracts', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python');
const oracle = path.join(desktop, 'tests/logical-generation-codec-reference.py');
const options = { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' },
  maxBuffer: 16 * 1024 * 1024 };
const codec = new LogicalGenerationCodec(), old = new GenerationCodec();
const invalid = (call) => assert.throws(call, { code: 'GENERATION_INVALID_DOCUMENT' });

test('logical exchange pins its released schema and all shared semantic sources', async () => {
  assert.equal(LOGICAL_GENERATION_CAPABILITY, 'desktop-generation.v2');
  execFileSync(process.execPath, [path.join(desktop, 'scripts/generate-logical-generation-contracts.mjs'), '--check'], { cwd: desktop });
  assert.ok(Object.hasOwn(logicalGenerationSourceHashes, 'contracts/desktop_generation_v1.py'));
  assert.ok(Object.hasOwn(logicalGenerationSourceHashes, 'contracts/desktop_generation_v2.py'));
  assert.ok(Object.hasOwn(logicalGenerationSourceHashes, 'contracts/schemas/logical-run-v1/run.schema.json'));
  for (const [source, expected] of Object.entries(logicalGenerationSourceHashes)) {
    assert.equal(createHash('sha256').update((await readFile(path.join(root, source), 'utf8')).replaceAll('\r\n', '\n')).digest('hex'), expected, source);
  }
});

test('logical prepare stays distinct while the six shared documents retain exact bytes', () => {
  const reference = JSON.parse(execFileSync(python, [oracle, '--fixtures'], options));
  assert.deepEqual(documents(), reference);
  for (const provider of ['openai', 'deepseek']) for (const [kind, value] of Object.entries(documents(provider))) {
    const before = structuredClone(value);
    const bytes = codec.encode(kind, value), decoded = codec.decode(kind, bytes);
    assert.deepEqual(decoded, value);
    assert.deepEqual(value, before);
    assert.ok(Object.isFrozen(decoded));
    if (kind === 'PrepareRequest' || kind === 'PreparedGeneration') {
      assert.ok(Object.isFrozen(decoded.request.execution_limits));
      invalid(() => old.decode(kind, bytes));
      invalid(() => codec.encode(kind, legacy()[kind]));
    } else assert.deepEqual(bytes, old.encode(kind, value));
  }
});

test('request and summary refuse legacy budgets, substituted adapters, missing selections and mixed versions', () => {
  for (const kind of ['PrepareRequest', 'PreparedGeneration']) {
    const changes = [
      (v) => { delete v.contract_version; }, (v) => { v.contract_version = 'desktop-generation.v1'; },
      (v) => { v.request = legacy().PrepareRequest.request; }, (v) => { v.request.budget = legacy().PrepareRequest.request.budget; },
      (v) => { v.request.deadline_at = '2026-12-08T00:00:00Z'; }, (v) => { delete v.request.model.configuration_ref; },
      (v) => { v.request.model.api_profile = 'deepseek.chat-completions.v1'; },
    ];
    for (const mutate of changes) { const value = documents()[kind]; mutate(value); invalid(() => codec.encode(kind, value)); }
  }
  const value = documents().PreparedGeneration;
  value.model_profile.adapter_version = 'langchain_models_v1';
  invalid(() => codec.encode('PreparedGeneration', value));
});

test('logical envelope retains 16KiB wire bound and checks the original bytes rather than normalized size', () => {
  assert.equal(GENERATION_MAX_REQUEST_BYTES, 16384);
  assert.equal(GENERATION_MAX_RESPONSE_BYTES, 262144);
  const request = documents().PrepareRequest;
  request.request.text = 'x';
  request.request.text = 'x'.repeat(1 + GENERATION_MAX_REQUEST_BYTES - codec.encode('PrepareRequest', request).length);
  assert.equal(codec.encode('PrepareRequest', request).length, GENERATION_MAX_REQUEST_BYTES);
  request.request.text += 'x';
  invalid(() => codec.encode('PrepareRequest', request));
  request.request.text = '\u4e2d'.repeat(6000);
  invalid(() => codec.encode('PrepareRequest', request));
  for (const kind of ['PrepareRequest', 'PreparedGeneration']) {
    const original = codec.encode(kind, documents()[kind]);
    const maximum = kind === 'PrepareRequest' ? GENERATION_MAX_REQUEST_BYTES : GENERATION_MAX_RESPONSE_BYTES;
    const padded = Buffer.concat([original, Buffer.alloc(maximum - original.length, 32)]);
    assert.deepEqual(codec.decode(kind, padded), documents()[kind]);
    invalid(() => codec.decode(kind, Buffer.concat([padded, Buffer.from(' ')])));
  }
});

test('logical counts remain exact and parser errors never echo a credential or cause', () => {
  for (const maximum of [1, Number.MAX_SAFE_INTEGER]) {
    const value = documents().PrepareRequest;
    value.request.execution_limits.max_loops = maximum;
    assert.equal(codec.decode('PrepareRequest', codec.encode('PrepareRequest', value)).request.execution_limits.max_loops, maximum);
  }
  const source = JSON.stringify(documents().PrepareRequest);
  for (const number of ['4.0', '4e0', '9007199254740992', '0', '-1', 'true', 'null']) {
    invalid(() => codec.decode('PrepareRequest', Buffer.from(source.replace('"max_loops":4', `"max_loops":${number}`))));
  }
  const marker = 'FAKE_LOGICAL_PRIVATE';
  for (const source of [`{"secret":"${marker}","secr\\u0065t":"second"}`, '\ufeff{}', '{"secret":"\\ud800"}']) {
    assert.throws(() => codec.decode('ConfirmRequest', Buffer.from(source)), (error) => {
      assert.equal(error.code, 'GENERATION_INVALID_DOCUMENT');
      assert.equal(error.cause, undefined);
      assert.equal(error.stack.includes(marker), false);
      return true;
    });
  }
});

test('Python and desktop agree on logical documents, summary bindings and original queued receipts', (t) => {
  const cases = [], add = (kind, value) => cases.push({ kind, document: JSON.stringify(value) });
  for (const [kind, value] of Object.entries(documents())) {
    add(kind, value);
    add(kind, { ...value, extra: true });
    for (const key of Object.keys(value)) { const missing = structuredClone(value); delete missing[key]; add(kind, missing); }
  }
  add('PreparedGeneration', documents('deepseek').PreparedGeneration);
  for (const change of [
    (v) => { v.provider_binding.config_version += 1; }, (v) => { v.provider_binding.config_id = 'other'; },
    (v) => { v.model_profile.model_id = 'other'; }, (v) => { v.model_profile.adapter_version = 'langchain_models_v1'; },
    (v) => { v.status.intent.sha256 = 'f'.repeat(64); }, (v) => { v.status.instance_id = 'other'; },
    (v) => { v.sources = []; }, (v) => { v.execution_mode = 'isolated_container'; },
    (v) => { v.sources.push({ id: 'other', version: 2, content_hash: 'e'.repeat(64) }); v.request.source_message_ids.push('other'); },
    (v) => { v.sources.push({ id: 'other', version: 2, content_hash: 'e'.repeat(64) }); v.request.source_message_ids.unshift('other'); },
  ]) { const value = documents().PreparedGeneration; change(value); add('PreparedGeneration', value); }
  for (const limit of [1, Number.MAX_SAFE_INTEGER, 0, -1, true, null, 1.5, Number.MAX_SAFE_INTEGER + 1]) {
    const value = documents().PrepareRequest; value.request.execution_limits.max_loops = limit; add('PrepareRequest', value);
  }
  for (const number of ['4.0', '4e0', '1e400']) cases.push({ kind: 'PrepareRequest',
    document: JSON.stringify(documents().PrepareRequest).replace('"max_loops":4', `"max_loops":${number}`) });
  for (const kind of ['PrepareRequest', 'PreparedGeneration']) add(kind, legacy()[kind]);
  for (const state of ['prepared', 'consumed', 'revoked']) for (const receipt of [null, run(), { ...run(), applied_input_seq: 2 }]) {
    add('GenerationStatus', { ...documents().GenerationStatus, state, run: receipt });
  }
  for (const secret of ['!', 'x'.repeat(4096), 'x'.repeat(4097), '\\'.repeat(4096), '\u4e2d', 'a b', 'line\n']) {
    add('ConfirmRequest', { ...documents().ConfirmRequest, secret });
  }
  const expected = JSON.parse(execFileSync(python, [oracle, '--cases'], { ...options, input: JSON.stringify(cases) }));
  const actual = cases.map(({ kind, document }) => {
    try { return { accepted: true, canonical: codec.encode(kind, codec.decode(kind, Buffer.from(document))).toString('utf8') }; }
    catch { return { accepted: false }; }
  });
  assert.deepEqual(actual, expected);
  t.diagnostic(`Compared ${cases.length} original wire variants with the Python codec.`);
});
