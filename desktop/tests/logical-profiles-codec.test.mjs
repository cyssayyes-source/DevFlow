import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { LogicalProfilesCodec, ProfilesCodec, LOGICAL_PROFILES_CAPABILITY } from '../dist/electron/main/backend/profilesCodec.js';
import { logicalProfilesSourceHashes } from '../dist/electron/main/backend/logicalProfilesContracts.generated.js';
import { documents as oldDocuments } from './profile-fixtures.mjs';
import { documents, envelope, record, registration } from './logical-profile-fixtures.mjs';

const desktop = path.dirname(path.dirname(fileURLToPath(import.meta.url))), root = path.dirname(desktop);
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const oracle = path.join(desktop, 'tests/logical-profiles-codec-reference.py');
const options = { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }, maxBuffer: 24 * 1024 * 1024 };
const codec = new LogicalProfilesCodec(), legacy = new ProfilesCodec();
const invalid = (kind, value) => assert.throws(() => codec.encode(kind, value), { code: 'PROFILES_INVALID_DOCUMENT' });

test('logical profile bundle pins stable v2 wire and both Python semantic sources', async () => {
  assert.equal(LOGICAL_PROFILES_CAPABILITY, 'desktop-profiles.v2');
  execFileSync(process.execPath, [path.join(desktop, 'scripts/generate-logical-profiles-contracts.mjs'), '--check']);
  assert.deepEqual(Object.keys(logicalProfilesSourceHashes), ['contracts/schemas/desktop-profiles-v2/profiles.schema.json',
    'contracts/desktop_profiles_v2.py', 'contracts/schemas/desktop-profiles-v1/profiles.schema.json',
    'contracts/desktop_profiles_v1.py', 'contracts/validation.py']);
  for (const [source, expected] of Object.entries(logicalProfilesSourceHashes)) {
    const sourceText = (await readFile(path.join(root, source), 'utf8')).replaceAll('\r\n', '\n');
    assert.equal(createHash('sha256').update(sourceText).digest('hex'), expected, source);
  }
});

test('all thirteen kinds match released Python fixtures with immutable original values', () => {
  const reference = JSON.parse(execFileSync(python, [oracle, '--fixtures'], options));
  assert.deepEqual(documents(), reference);
  for (const [kind, value] of Object.entries(reference)) {
    const before = structuredClone(value), decoded = codec.decode(kind, codec.encode(kind, value));
    assert.deepEqual(decoded, value);
    assert.deepEqual(value, before);
    assert.ok(Object.isFrozen(decoded));
    if (decoded.record) assert.ok(Object.isFrozen(decoded.record.model_profile));
    if (decoded.items) assert.ok(Object.isFrozen(decoded.items));
  }
});

test('v1 requests keep their exact bytes while response modes cannot silently cross protocols', () => {
  for (const [kind, value] of Object.entries(documents())) {
    if (['ProfileRecord', 'MutationResult', 'RecordResult', 'ProfilePage', 'ProfileHistory'].includes(kind)) {
      invalid(kind, oldDocuments()[kind]);
      assert.throws(() => legacy.encode(kind, value), { code: 'PROFILES_INVALID_DOCUMENT' });
    } else assert.deepEqual(codec.encode(kind, value), legacy.encode(kind, value));
  }
  invalid('RecordResult', { ...envelope(), record: record(), contract_version: 'desktop-profiles.v1' });
  invalid('RecordResult', { ...envelope(), record: record(), registration_mode: 'budget.v1' });
});

test('mixed histories and old registration receipts retain original modes, policy and technical limits', () => {
  const old = record({ logical: false, status: 'historical' });
  old.policy.timeout_seconds = 59;
  old.policy.max_tool_calls = 3;
  const value = { ...envelope(), config_id: 'config_one', items: [old, record({ version: 2 })], next_after_version: null };
  assert.deepEqual(codec.decode('ProfileHistory', codec.encode('ProfileHistory', value)), value);
  const replay = registration({ logical: false, status: 'revoked' });
  assert.equal(codec.decode('MutationResult', codec.encode('MutationResult', replay)).record.limits_mode, 'budget.v1');
  assert.equal(replay.registration_mode, 'loop_only.v1');
  assert.equal(Object.hasOwn(value.items[1].policy, 'max_loops'), false);
});

test('mode, adapter, policy, record bindings, receipts and page evidence match Python accept/reject decisions', () => {
  const cases = [];
  const add = (kind, value) => cases.push({ kind, document: JSON.stringify(value) });
  for (const [kind, value] of Object.entries(documents())) {
    add(kind, value);
    for (const key of Object.keys(value)) { const changed = structuredClone(value); delete changed[key]; add(kind, changed); }
    add(kind, { ...value, secret: 'FAKE_NOT_A_KEY' });
  }
  for (const logical of [true, false]) for (const provider of ['openai', 'deepseek']) for (const status of ['current', 'historical', 'revoked']) {
    add('ProfileRecord', record({ logical, provider, status }));
  }
  for (const [field, replacement] of [['limits_mode', 'budget.v1'], ['model_profile.adapter_version', 'langchain_models_v1'],
    ['model_profile.capability_version', 'desktop-readonly-v2'], ['policy.policy_id', 'desktop-readonly-v2'], ['policy.version', 2],
    ['provider_binding.config_version', 2], ['proposal.credential_ref', 'foreign'], ['profile_version', true], ['policy.max_loops', 10]]) {
    const value = record(), keys = field.split('.');
    let parent = value;
    for (const key of keys.slice(0, -1)) parent = parent[key];
    parent[keys.at(-1)] = replacement;
    add('ProfileRecord', value);
  }
  const old = record({ logical: false }); old.model_profile.capability_version = 'different'; add('ProfileRecord', old);
  for (const changes of [{ receipt: null }, { record: null }, { receipt: { ...registration().receipt, config_version: 2 } }]) {
    add('MutationResult', { ...registration(), ...changes });
  }
  for (const changes of [{ next_after: 'foreign' }, { items: [record(), record()] }, { items: [record({ status: 'historical' })] }]) {
    add('ProfilePage', { ...documents().ProfilePage, ...changes });
  }
  const expected = JSON.parse(execFileSync(python, [oracle, '--cases'], { ...options, input: JSON.stringify(cases) }));
  const actual = cases.map(({ kind, document }) => {
    try { const value = codec.decode(kind, Buffer.from(document)); return { accepted: true, canonical: codec.encode(kind, value).toString('utf8') }; }
    catch { return { accepted: false }; }
  });
  assert.deepEqual(actual, expected);
  assert.ok(cases.length > 120);
});

test('strict bytes and whole-envelope size limits reject ambiguous wire without leaking content', () => {
  const valid = JSON.stringify(documents().RecordResult);
  for (const body of ['\ufeff' + valid, valid + ' null', valid.replace('"profile_version":1', '"profile_version":1.0'),
    valid.replace('"limits_mode":"loop_only.v1"', '"limits_mode":"budget.v1","limits_mode":"loop_only.v1"'),
    '{"secret":"FAKE_NOT_A_KEY","secret":"replacement"}', Buffer.from([0xff])]) {
    assert.throws(() => codec.decode('RecordResult', Buffer.from(body)), (error) => {
      assert.equal(error.code, 'PROFILES_INVALID_DOCUMENT'); assert.ok(!String(error.stack).includes('FAKE_NOT_A_KEY')); return true;
    });
  }
  for (const [kind, maximum] of [['RegisterRequest', 16_384], ['RecordResult', 262_144]]) {
    const bytes = codec.encode(kind, documents()[kind]), padded = Buffer.concat([bytes, Buffer.alloc(maximum - bytes.length, 32)]);
    assert.deepEqual(codec.decode(kind, padded), documents()[kind]);
    assert.throws(() => codec.decode(kind, Buffer.concat([padded, Buffer.from(' ')])), { code: 'PROFILES_INVALID_DOCUMENT' });
  }
});
