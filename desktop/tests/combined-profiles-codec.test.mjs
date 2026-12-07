import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { CombinedProfilesCodec, LogicalProfilesCodec, ProfilesCodec, COMBINED_PROFILES_CAPABILITY } from '../dist/electron/main/backend/profilesCodec.js';
import { combinedProfilesSourceHashes } from '../dist/electron/main/backend/combinedProfilesContracts.generated.js';
import { documents, envelope, record, registration } from './combined-profile-fixtures.mjs';

const desktop = path.dirname(path.dirname(fileURLToPath(import.meta.url))), root = path.dirname(desktop);
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const oracle = path.join(desktop, 'tests/combined-profiles-codec-reference.py');
const options = { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }, maxBuffer: 24 * 1024 * 1024 };
const codec = new CombinedProfilesCodec(), logical = new LogicalProfilesCodec(), legacy = new ProfilesCodec();
const invalid = (kind, value) => assert.throws(() => codec.encode(kind, value), { code: 'PROFILES_INVALID_DOCUMENT' });

test('v3 bundle pins its schema and all inherited Python semantic sources', async () => {
  assert.equal(COMBINED_PROFILES_CAPABILITY, 'desktop-profiles.v3');
  execFileSync(process.execPath, [path.join(desktop, 'scripts/generate-combined-profiles-contracts.mjs'), '--check']);
  assert.deepEqual(Object.keys(combinedProfilesSourceHashes), ['contracts/schemas/desktop-profiles-v3/profiles.schema.json',
    'contracts/desktop_profiles_v3.py', 'contracts/desktop_profiles_v2.py', 'contracts/schemas/desktop-profiles-v1/profiles.schema.json',
    'contracts/desktop_profiles_v1.py', 'contracts/validation.py']);
  for (const [source, expected] of Object.entries(combinedProfilesSourceHashes)) {
    assert.equal(createHash('sha256').update((await readFile(path.join(root, source), 'utf8')).replaceAll('\r\n', '\n')).digest('hex'), expected);
  }
});

test('all released v3 documents preserve canonical request bytes and original frozen values', () => {
  const reference = JSON.parse(execFileSync(python, [oracle, '--fixtures'], options));
  assert.deepEqual(documents(), reference);
  for (const [kind, value] of Object.entries(reference)) {
    const before = structuredClone(value), bytes = codec.encode(kind, value), decoded = codec.decode(kind, bytes);
    assert.deepEqual(decoded, value); assert.deepEqual(value, before); assert.ok(Object.isFrozen(decoded));
    if (decoded.record) assert.ok(Object.isFrozen(decoded.record.tool_catalog.manifest_ref));
    if (decoded.items) assert.ok(Object.isFrozen(decoded.items));
    if (['ProfileRecord', 'MutationResult', 'RecordResult', 'ProfilePage', 'ProfileHistory'].includes(kind)) {
      for (const old of [logical, legacy]) assert.throws(() => old.encode(kind, value), { code: 'PROFILES_INVALID_DOCUMENT' });
    } else for (const old of [logical, legacy]) assert.deepEqual(old.encode(kind, value), bytes);
  }
});

test('budget, logical read-only and combined histories retain policy values without conversion or grants', () => {
  const budget = record({ logical: false, combined: false, status: 'historical' });
  budget.policy.timeout_seconds = 59; budget.policy.max_tool_calls = 3;
  const readOnly = record({ combined: false, version: 2, status: 'historical' });
  const combined = record({ version: 3 });
  const value = { ...envelope(), config_id: 'config_one', items: [budget, readOnly, combined], next_after_version: null };
  assert.deepEqual(codec.decode('ProfileHistory', codec.encode('ProfileHistory', value)), value);
  for (const old of [budget, readOnly]) assert.deepEqual(codec.encode('ProfileRecord', old), logical.encode('ProfileRecord', old));
  for (const entry of value.items) assert.equal(Object.hasOwn(entry.policy, 'max_loops'), false);
  const replay = registration({ combined: false, logical: false, status: 'revoked' });
  assert.equal(codec.decode('MutationResult', codec.encode('MutationResult', replay)).record.limits_mode, 'budget.v1');
  assert.equal(replay.registration_mode, 'loop_only.v1');
});

test('v3 policy, mode, types, bindings and page invariants match the released Python oracle', () => {
  const cases = [];
  const add = (kind, value) => cases.push({ kind, document: JSON.stringify(value) });
  for (const [kind, value] of Object.entries(documents())) {
    add(kind, value);
    for (const key of Object.keys(value)) { const copy = structuredClone(value); delete copy[key]; add(kind, copy); }
    add(kind, { ...value, secret: 'FAKE_NOT_A_KEY' });
  }
  for (const policy of [{ combined: true }, { combined: false }, { combined: false, logical: false }]) {
    for (const provider of ['openai', 'deepseek']) for (const status of ['current', 'historical', 'revoked']) add('ProfileRecord', record({ ...policy, provider, status }));
    for (const [field, replacement] of [['limits_mode', 'other'], ['model_profile.adapter_version', 'unknown'],
      ['model_profile.capability_version', 'other'], ['policy.policy_id', 'other'], ['profile_version', true],
      ['provider_binding.config_version', 2], ['proposal.credential_ref', 'foreign'], ['policy.max_loops', 10]]) {
      const copy = record(policy), keys = field.split('.'); let parent = copy;
      for (const key of keys.slice(0, -1)) parent = parent[key]; parent[keys.at(-1)] = replacement; add('ProfileRecord', copy);
    }
  }
  const mismatchedPolicy = record(); mismatchedPolicy.policy.policy_id = 'desktop-readonly-logical-v1'; add('ProfileRecord', mismatchedPolicy);
  const mixedAdapter = record(); mixedAdapter.model_profile.adapter_version = 'langchain_models_v1'; add('ProfileRecord', mixedAdapter);
  for (const changes of [{ receipt: null }, { record: null }, { receipt: { ...registration().receipt, profile_sha256: 'd'.repeat(64) } }])
    add('MutationResult', { ...registration(), ...changes });
  for (const changes of [{ next_after: 'foreign' }, { items: [record(), record()] }, { items: [record({ status: 'historical' })] }])
    add('ProfilePage', { ...documents().ProfilePage, ...changes });
  add('ProfileHistory', { ...documents().ProfileHistory, config_id: 'foreign' });
  const expected = JSON.parse(execFileSync(python, [oracle, '--cases'], { ...options, input: JSON.stringify(cases) }));
  const actual = cases.map(({ kind, document }) => {
    try { const value = codec.decode(kind, Buffer.from(document)); return { accepted: true, canonical: codec.encode(kind, value).toString('utf8') }; }
    catch { return { accepted: false }; }
  });
  assert.deepEqual(actual, expected); assert.ok(cases.length > 130);
});

test('v3 strict bytes, response identity and full-envelope bounds cannot be bypassed', () => {
  const document = JSON.stringify(documents().RecordResult);
  for (const bytes of ['\ufeff' + document, document + ' null', document.replace('"profile_version":1', '"profile_version":1e0'),
    document.replace('"contract_version":"desktop-profiles.v3"', '"contract_version":"desktop-profiles.v2","contract_version":"desktop-profiles.v3"'), Buffer.from([0xff])])
    assert.throws(() => codec.decode('RecordResult', Buffer.from(bytes)), { code: 'PROFILES_INVALID_DOCUMENT' });
  for (const version of ['desktop-profiles.v1', 'desktop-profiles.v2']) invalid('RecordResult', { ...documents().RecordResult, contract_version: version });
  invalid('RecordResult', { ...documents().RecordResult, registration_mode: 'budget.v1' });
  for (const [kind, maximum] of [['RegisterRequest', 16_384], ['RecordResult', 262_144]]) {
    const bytes = codec.encode(kind, documents()[kind]), padded = Buffer.concat([bytes, Buffer.alloc(maximum - bytes.length, 32)]);
    assert.deepEqual(codec.decode(kind, padded), documents()[kind]);
    assert.throws(() => codec.decode(kind, Buffer.concat([padded, Buffer.from(' ')])), { code: 'PROFILES_INVALID_DOCUMENT' });
  }
});
