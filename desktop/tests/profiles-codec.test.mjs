import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { ProfilesCodec, ProfilesError, canonicalProfileEndpoint, PROFILES_CAPABILITY, PROFILES_MAX_REQUEST_BYTES,
  PROFILES_MAX_RESPONSE_BYTES } from '../dist/electron/main/backend/profilesCodec.js';
import { profilesSourceHashes } from '../dist/electron/main/backend/profilesContracts.generated.js';
import { documents, envelope, proposal, receipt, record } from './profile-fixtures.mjs';

const desktop = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const root = path.dirname(desktop);
const candidate = path.join(root, '.venv-contracts', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python');
const oracle = path.join(desktop, 'tests/profiles-codec-reference.py');
const options = { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }, maxBuffer: 24 * 1024 * 1024 };
const codec = new ProfilesCodec();
const invalid = (call) => assert.throws(call, { code: 'PROFILES_INVALID_DOCUMENT' });

test('profile bundle pins released source and endpoint semantics dependencies', async () => {
  assert.equal(PROFILES_CAPABILITY, 'desktop-profiles.v1');
  execFileSync(process.execPath, [path.join(desktop, 'scripts/generate-profiles-contracts.mjs'), '--check'], { cwd: desktop });
  assert.deepEqual(Object.keys(profilesSourceHashes), ['contracts/schemas/desktop-profiles-v1/profiles.schema.json',
    'contracts/desktop_profiles_v1.py', 'contracts/schemas/desktop-generation-v1/generation.schema.json',
    'contracts/schemas/tools-v2/tools.schema.json', 'contracts/validation.py', 'backend/src/devflow/application/common/credentials.py']);
  for (const [source, expected] of Object.entries(profilesSourceHashes)) {
    const text = (await readFile(path.join(root, source), 'utf8')).replaceAll('\r\n', '\n');
    assert.equal(createHash('sha256').update(text).digest('hex'), expected, source);
  }
});

test('all thirteen document kinds preserve exact original values and freeze decoded descendants', () => {
  const reference = JSON.parse(execFileSync(python, [oracle, '--fixtures'], options));
  assert.deepEqual(documents(), reference);
  for (const [kind, value] of Object.entries(reference)) {
    const before = structuredClone(value);
    const decoded = codec.decode(kind, codec.encode(kind, value));
    assert.deepEqual(decoded, value);
    assert.deepEqual(value, before);
    assert.ok(Object.isFrozen(decoded));
    if ('record' in decoded && decoded.record) assert.ok(Object.isFrozen(decoded.record.policy));
  }
  const original = record({ status: 'historical' });
  original.policy = { policy_id: 'original_policy', version: 2, max_output_tokens: 2048, timeout_seconds: 59, max_tool_calls: 3 };
  original.model_profile.adapter_version = 'official_sdk_v1';
  original.model_profile.capability_version = 'original_policy';
  original.capabilities = ['workspace_read', 'workspace_write'];
  assert.deepEqual(codec.decode('ProfileRecord', codec.encode('ProfileRecord', original)), original);
  const preserved = proposal(); preserved.endpoint = 'HTTPS://EXAMPLE.COM:443/v1/';
  assert.equal(codec.decode('Proposal', codec.encode('Proposal', preserved)).endpoint, preserved.endpoint);
});

test('HTTPS endpoint validation and explicit canonicalization match Python without DNS or response rewriting', () => {
  const endpoints = [
    'https://example.com', 'HTTPS://EXAMPLE.COM:443/v1/', 'https://example.com:8443/api/v1', 'https://localhost/v1',
    'https://127.0.0.1/v1', 'https://[::1]:443/v1', 'https://[2001:db8::1]/v1', 'https://xn--bcher-kva.example/v1',
    'https://example.com/' + 'x'.repeat(2028), 'https://EXAMPLE.com:000443/v1/', 'https://[::ffff:192.0.2.128]:444/v1/',
    'https://[0:0:0:0:0:0:0:1]/v1', 'https://example.com:00000000000000000000000000000000000000000000443/v1',
    'https://1.2.3.a/v1', 'https://0xdead.example/v1', 'https://example.com/~safe-._/v1',
    'http://localhost/v1', 'file:///path', '//provider.example/v1', 'https:///v1', 'https://user:password@example.com/v1',
    'https://user@example.com', 'https://example.com?q=secret', 'https://example.com#secret', 'https://example.com/%2f',
    'https://example.com\\x', 'https://example.com/v1\n', ' https://example.com', 'https://\u6a21\u578b.example',
    'https://example.com:0', 'https://example.com:65536', 'https://example.com:', 'https://example.com:notaport',
    'https://example.com/../v1', 'https://example.com/./v1', 'https://example.com//v1', 'https://example.com/v1;param',
    'https://example.com./v1', 'https://-example.com', 'https://a..example', 'https://1.2.3', 'https://0x7f000001',
    'https://127.1', 'https://2130706433', 'https://001.2.3.4', 'https://[v1.a]/v1', 'https://[fe80::1%25eth0]/v1',
    'https://[::ffff:192.000.2.1]/v1', 'https://a'.repeat(130),
  ];
  const cases = endpoints.map((endpoint) => ({ kind: 'Proposal', document: JSON.stringify({ ...proposal(), endpoint }) }));
  const expectedDocuments = JSON.parse(execFileSync(python, [oracle, '--cases'], { ...options, input: JSON.stringify(cases) }));
  const actualDocuments = cases.map(({ kind, document }) => {
    try { const value = codec.decode(kind, Buffer.from(document)); return { accepted: true, canonical: codec.encode(kind, value).toString('utf8') }; }
    catch { return { accepted: false }; }
  });
  assert.deepEqual(actualDocuments, expectedDocuments);
  const expectedEndpoints = JSON.parse(execFileSync(python, [oracle, '--endpoints'], { ...options, input: JSON.stringify(endpoints) }));
  const actualEndpoints = endpoints.map((endpoint) => {
    try { return { accepted: true, canonical: canonicalProfileEndpoint(endpoint) }; }
    catch { return { accepted: false }; }
  });
  assert.deepEqual(actualEndpoints, expectedEndpoints);
});

test('record bindings and receipt correlation are exact while historical mutation status may advance', () => {
  const mutations = [
    (v) => { v.proposal.config_id = 'other'; }, (v) => { v.proposal.credential_ref = 'other'; },
    (v) => { v.proposal.endpoint = 'https://other.example/v1'; }, (v) => { v.proposal.expected_version = 1; },
    (v) => { v.provider_binding.config_version = 2; }, (v) => { v.provider_binding.purpose = 'probe'; },
    (v) => { v.model_profile.model_id = 'other'; }, (v) => { v.model_profile.api_profile = 'deepseek.chat-completions.v1'; },
    (v) => { v.profile_version = 2; },
  ];
  for (const mutate of mutations) { const value = record(); mutate(value); invalid(() => codec.validate('ProfileRecord', value)); }
  for (const action of ['register', 'revoke']) for (const status of ['current', 'historical', 'revoked']) {
    codec.validate('MutationResult', { ...envelope(), receipt: receipt({ action }), record: record({ status }) });
  }
  codec.validate('MutationResult', { ...envelope(), receipt: null, record: null });
  invalid(() => codec.validate('MutationResult', { ...envelope(), receipt: null, record: record() }));
  for (const [field, value] of [['config_id', 'other'], ['config_version', 2], ['profile_sha256', 'f'.repeat(64)]]) {
    invalid(() => codec.validate('MutationResult', { ...envelope(), receipt: { ...receipt(), [field]: value }, record: record() }));
  }
});

test('head and history pages preserve independent observations, strict order and exact item cursors', () => {
  const heads = [record({ config_id: 'config_a' }), record({ config_id: 'config_b', status: 'revoked' })];
  const history = [record({ version: 1, status: 'historical' }), record({ version: 3, status: 'revoked' })];
  for (const next_after of [null, 'config_b']) codec.validate('ProfilePage', { ...envelope(), items: heads, next_after });
  for (const next_after_version of [null, 3]) codec.validate('ProfileHistory', { ...envelope(), config_id: 'config_one', items: history, next_after_version });
  for (const [items, next_after] of [[heads.toReversed(), null], [[heads[0], heads[0]], null], [heads, 'config_a'],
    [[], 'config_a'], [[record({ status: 'historical' })], null]]) invalid(() => codec.validate('ProfilePage', { ...envelope(), items, next_after }));
  for (const [items, next_after_version] of [[history.toReversed(), null], [[history[0], history[0]], null], [history, 1],
    [[], 1], [[record({ config_id: 'other' })], null]]) invalid(() => codec.validate('ProfileHistory', { ...envelope(), config_id: 'config_one', items, next_after_version }));
  const fifty = Array.from({ length: 50 }, (_, i) => record({ config_id: `config_${String(i).padStart(2, '0')}` }));
  codec.validate('ProfilePage', { ...envelope(), items: fifty, next_after: null });
  invalid(() => codec.validate('ProfilePage', { ...envelope(), items: [...fifty, record({ config_id: 'config_50' })], next_after: null }));
});

test('actual request and response byte boundaries include padding and reject oversized whole pages', () => {
  for (const [kind, maximum] of [['GetRequest', PROFILES_MAX_REQUEST_BYTES], ['RecordResult', PROFILES_MAX_RESPONSE_BYTES]]) {
    const value = documents()[kind], body = codec.encode(kind, value);
    const padded = Buffer.concat([body, Buffer.alloc(maximum - body.length, 32)]);
    assert.deepEqual(codec.decode(kind, padded), value);
    invalid(() => codec.decode(kind, Buffer.concat([padded, Buffer.from(' ')])));
  }
  const items = Array.from({ length: 50 }, (_, index) => {
    const value = record({ config_id: `config_${String(index).padStart(2, '0')}` });
    value.proposal.endpoint = value.provider_binding.endpoint = 'https://example.com/' + 'x'.repeat(2028);
    value.proposal.model_id = value.model_profile.model_id = '\u0001'.repeat(256);
    return value;
  });
  invalid(() => codec.encode('ProfilePage', { ...envelope(), items, next_after: null }));
});

test('strict JSON and object checks reject ambiguity and never echo rejected data', () => {
  const marker = 'FAKE_SENSITIVE_MARKER';
  const invalidBytes = ['{"secret":"' + marker + '","secret":"replacement"}',
    '{"proposal":{"endpoint":"a","endpo\\u0069nt":"b"}}', '{} trailing', '{"x":NaN}', '{"x":Infinity}',
    '{"x":1,}', '{"x":"\\ud800"}', '\ufeff{}', '['.repeat(66) + ']'.repeat(66),
    JSON.stringify(documents().RevokeRequest).replace('"expected_version":1', '"expected_version":1.0'),
    JSON.stringify(documents().RevokeRequest).replace('"expected_version":1', '"expected_version":1e0')].map((v) => Buffer.from(v));
  invalidBytes.push(Buffer.from([0xff]), Buffer.from([0xf0, 0x9f]));
  for (const bytes of invalidBytes) assert.throws(() => codec.decode('RegisterRequest', bytes), (error) => {
    assert.ok(error instanceof ProfilesError); assert.equal(error.code, 'PROFILES_INVALID_DOCUMENT');
    assert.equal(error.cause, undefined); assert.equal(error.stack.includes(marker), false); return true;
  });
  let calls = 0;
  const accessor = Object.defineProperty({}, 'endpoint', { enumerable: true, get() { calls += 1; return marker; } });
  const hidden = Object.defineProperty(proposal(), 'secret', { value: marker });
  const cycle = {}; cycle.self = cycle;
  for (const value of [accessor, hidden, cycle, [], new Date(), { ...proposal(), [Symbol('secret')]: marker },
    Object.assign(Object.create({ secret: marker }), proposal())]) invalid(() => codec.encode('Proposal', value));
  assert.equal(calls, 0);
  for (const kind of ['unknown', '__proto__', [], null]) invalid(() => codec.decode(kind, Buffer.from('{}')));
});

test('Python and TypeScript agree on complete shapes, bounds, historical values and wire integers', () => {
  const cases = [], add = (kind, value) => cases.push({ kind, document: JSON.stringify(value) });
  for (const [kind, value] of Object.entries(documents())) {
    add(kind, value); add(kind, { ...value, secret: 'FAKE_SECRET' });
    for (const key of Object.keys(value)) { const missing = structuredClone(value); delete missing[key]; add(kind, missing); }
  }
  for (const provider of ['openai', 'deepseek']) for (const version of [1, 2, Number.MAX_SAFE_INTEGER]) {
    for (const status of ['current', 'historical', 'revoked']) add('ProfileRecord', record({ provider, version, status }));
  }
  for (const [field, values] of Object.entries({ expected_version: [null, 1, Number.MAX_SAFE_INTEGER - 1, 0, -1, true, Number.MAX_SAFE_INTEGER],
    model_id: ['', '\u6a21\u578b', '\u0001'.repeat(256), 'x'.repeat(257)], config_id: ['', 'ref/name', 'ref\n', 'x'.repeat(129)],
    provider_id: ['OpenAI', 'anthropic', true], thinking: [true, 1, 'false'], streaming: [1, null] })) {
    for (const value of values) add('Proposal', { ...proposal(), [field]: value });
  }
  for (const field of ['version', 'max_output_tokens', 'timeout_seconds', 'max_tool_calls']) {
    for (const number of [0, 1, true, 1.5, 1048577]) { const value = record(); value.policy[field] = number; add('ProfileRecord', value); }
  }
  const original = record({ status: 'historical' });
  original.policy = { policy_id: 'original_policy', version: 2, max_output_tokens: 2048, timeout_seconds: 59, max_tool_calls: 3 };
  original.model_profile.adapter_version = 'official_sdk_v1'; original.model_profile.capability_version = 'original_policy';
  original.capabilities = ['workspace_read', 'workspace_write']; add('ProfileRecord', original);
  for (const spelling of ['1.0', '1e0', '9007199254740992', '-1', 'true', '1e400']) {
    cases.push({ kind: 'RevokeRequest', document: JSON.stringify(documents().RevokeRequest).replace('"expected_version":1', `"expected_version":${spelling}`) });
  }
  for (const document of ['{} {}', '{"x":1,"x":2}', '{"x":1,}', '\ufeff{}', '{"x":"\\ud800"}', '{"x":NaN}']) cases.push({ kind: 'Proposal', document });
  const expected = JSON.parse(execFileSync(python, [oracle, '--cases'], { ...options, input: JSON.stringify(cases) }));
  const actual = cases.map(({ kind, document }) => {
    try { const value = codec.decode(kind, Buffer.from(document)); return { accepted: true, canonical: codec.encode(kind, value).toString('utf8') }; }
    catch { return { accepted: false }; }
  });
  assert.deepEqual(actual, expected);
  assert.ok(cases.length >= 160);
});
