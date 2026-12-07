import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { test } from 'node:test';
import path from 'node:path';
import { LogicalObservationCodec, LOGICAL_SNAPSHOT_MAX_BYTES, LOGICAL_EVENT_MAX_BYTES } from '../dist/electron/main/backend/logicalObservationCodec.js';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';
import { BackendContractError } from '../dist/electron/main/backend/contractJson.js';
import { BackendHttpTransport } from '../dist/electron/main/backend/httpTransport.js';
import { DesktopLifecycleClient } from '../dist/electron/main/backend/lifecycleClient.js';
import { OwnerHandshakeCodec } from '../dist/electron/main/backend/ownerHandshakeCodec.js';
import { fixtures, frame, root, oracle } from './logical-observation-fixtures.mjs';

const codec = new LogicalObservationCodec(), legacy = new FrozenV2BackendContractCodec();
const bytes = (value) => Buffer.from(JSON.stringify(value));
const decode = (kind, text) => kind === 'snapshot' ? codec.decodeSnapshot(Buffer.from(text)) : codec.decodeEvent(Buffer.from(text));
const binding = { host: '127.0.0.1', port: 45123, token: 'ab'.repeat(32) };
const json = (value, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'content-type': 'application/json' } });
const listening = (capabilities = [], versions = {}) => ({ protocol_version: 2, launch_id: 'launch_one', instance_id: 'desktop_instance',
  host: binding.host, port: binding.port, phase: 'listening', versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1, ...versions },
  capabilities: ['desktop.owner_watch', ...capabilities], owner_watch: { transport: 'inherited_pipe', descriptor: 3, verified: true },
  compatible: true, proof: 'c'.repeat(64) });

test('logical schema and semantic sources are pinned alongside frozen and accounting dependencies', () => {
  for (const script of ['logical-observation', 'accounting', 'backend']) execFileSync(process.execPath,
    [path.join(root, `desktop/scripts/generate-${script}-contracts.mjs`), '--check'], { cwd: root });
});

test('official snapshot keeps original facts with immutable accounting and rejects legacy mode mixing', () => {
  const value = codec.decodeSnapshot(bytes(fixtures.snapshot));
  assert.deepEqual(value, fixtures.snapshot);
  for (const part of [value, value.run, value.accounting, value.accounting.limits, value.inputs.items]) assert.ok(Object.isFrozen(part));
  assert.throws(() => codec.decodeSnapshot(bytes(fixtures.http.getRun.response)));
  assert.throws(() => legacy.validateResponse('getRun', 200, value));
  assert.throws(() => codec.decodeSnapshot(bytes({ ...value, budget: fixtures.http.getRun.response.budget })));
  for (const [operation, fixture] of Object.entries(fixtures.http)) if (!['getRun', 'streamRunEvents'].includes(operation)) {
    codec.validateResponse(operation, fixture.status, fixture.response);
  }
});

test('all original lifecycle events and accounting retain exact SSE binding; legacy budget is refused', () => {
  for (const event of [...Object.values(fixtures.events), fixtures.accounting]) {
    if (event.type === 'budget.updated') { assert.throws(() => codec.decodeEvent(bytes(event))); continue; }
    assert.deepEqual(codec.decodeEvent(bytes(event)), event);
    codec.validateEvent(frame(event), event);
    assert.throws(() => codec.validateEvent({ ...frame(event), id: `${event.run_id}:999` }, event));
    assert.throws(() => codec.validateEvent({ ...frame(event), event: 'unknown' }, event));
  }
  assert.throws(() => legacy.validateEvent(frame(fixtures.accounting), fixtures.accounting));
});

test('Python oracle matches source, lifecycle, accounting and numeric spelling refusal boundaries', () => {
  const cases = [];
  const add = (kind, value) => cases.push({ kind, document: JSON.stringify(value) });
  add('snapshot', fixtures.snapshot); add('snapshot', fixtures.http.getRun.response);
  add('event', fixtures.accounting);
  for (const event of Object.values(fixtures.events)) add('event', event);
  for (const mutate of [
    (v) => { v.accounting.run_id = 'foreign'; },
    (v) => { v.accounting.consumed.logical_steps = v.accounting.limits.max_loops + 1; },
    (v) => { v.messages.items[0].based_input_seq = 100; },
    (v) => { v.messages.items[0].context_revision = 100; },
    (v) => { v.question.run_id = 'foreign'; },
    (v) => { v.run.blocking_question_id = null; },
    (v) => { v.accounting.reserved.tokens = -1; },
  ]) { const value = structuredClone(fixtures.snapshot); mutate(value); add('snapshot', value); }
  for (const kind of ['snapshot', 'event']) {
    const original = JSON.stringify(kind === 'snapshot' ? fixtures.snapshot : fixtures.accounting);
    for (const spelling of ['2.0', '2e0', '2.0000000000000001', 'true', '9007199254740992']) {
      cases.push({ kind, document: original.replace('"logical_steps":2', `"logical_steps":${spelling}`) });
    }
    for (const text of ['null', '[]', 'true', '"data"', '\ufeff{}', '{"x":1,"x":2}', '{"x":NaN}', '{"x":"\\ud800"}']) {
      cases.push({ kind, document: text });
    }
    cases.push({ kind, document: original.replace('"active_seconds":3600.125', '"active_seconds":1e-9') });
  }
  for (const version of [2, 3]) for (const key of ['schema_version', 'seq', 'run_version']) {
    const value = version === 3 ? fixtures.accounting : fixtures.events['run.status_changed'];
    cases.push({ kind: 'event', document: JSON.stringify(value).replace(`"${key}":${value[key]}`, `"${key}":${value[key]}.0`) });
  }
  const expected = oracle('--cases', cases);
  cases.forEach((item, index) => {
    let actual;
    try { actual = { accepted: true, value: decode(item.kind, item.document) }; } catch { actual = { accepted: false }; }
    assert.deepEqual(actual, expected[index], `${index}: ${item.kind}`);
  });
});

test('strict byte bounds, malformed scalars and hostile objects never expose rejected content', () => {
  for (const [kind, maximum, fixture] of [['snapshot', LOGICAL_SNAPSHOT_MAX_BYTES, fixtures.snapshot], ['event', LOGICAL_EVENT_MAX_BYTES, fixtures.accounting]]) {
    const content = bytes(fixture), padded = Buffer.concat([content, Buffer.alloc(maximum - content.length, 32)]);
    const read = (value) => kind === 'snapshot' ? codec.decodeSnapshot(value) : codec.decodeEvent(value);
    assert.deepEqual(read(padded), fixture);
    for (const invalid of [Buffer.concat([padded, Buffer.from(' ')]), Buffer.alloc(0), Buffer.from([0xff]), Buffer.from('null'), null]) {
      assert.throws(() => read(invalid), BackendContractError);
    }
  }
  let invoked = false;
  const hostile = { ...fixtures.snapshot };
  Object.defineProperty(hostile, 'accounting', { enumerable: true, get() { invoked = true; throw new Error('PRIVATE'); } });
  assert.throws(() => codec.validateResponse('getRun', 200, hostile), (error) => !String(error).includes('PRIVATE'));
  assert.equal(invoked, false);
});

test('HTTP preserves a BOM for the strict codec to reject and never strips it into a valid snapshot', async () => {
  for (const logical of [false, true]) {
    const transport = new BackendHttpTransport(binding, logical ? codec : legacy, {
      observationProtocol: logical ? 'logical-observation.v1' : 'frozen-v2',
      fetch: async () => new Response('\ufeff' + JSON.stringify(logical ? fixtures.snapshot : fixtures.http.getRun.response),
        { headers: { 'content-type': 'application/json' } }),
    });
    await assert.rejects(transport.request({ operation: 'getRun', id: 'run_demo' }), { code: 'BACKEND_INVALID_RESPONSE' });
    transport.disconnect();
  }
});

test('lifecycle independently gates, caches and retires logical observation without inferring it from generation', async () => {
  for (const capabilities of [[], ['run.observe'], ['desktop-generation.v2'], ['run.control']]) {
    const value = new DesktopLifecycleClient(binding, listening(capabilities), new OwnerHandshakeCodec());
    assert.throws(() => value.createLogicalObservationTransport(), { code: 'OBSERVATION_CAPABILITY_UNAVAILABLE' });
    value.close();
  }
  for (const key of ['api', 'event', 'hitl', 'question']) {
    const value = new DesktopLifecycleClient(binding, listening(['logical-observation.v1'], { [key]: 9 }), new OwnerHandshakeCodec());
    assert.throws(() => value.createLogicalObservationTransport(), { code: 'PROTOCOL_INCOMPATIBLE' }); value.close();
  }
  const value = new DesktopLifecycleClient(binding, listening(['logical-observation.v1']), new OwnerHandshakeCodec());
  const logical = value.createLogicalObservationTransport(), old = value.createBackendTransport();
  assert.equal(logical, value.createLogicalObservationTransport()); assert.notEqual(logical, old);
  assert.equal(logical.observationProtocol, 'logical-observation.v1'); assert.equal(old.observationProtocol, 'frozen-v2');
  value.retire();
  for (const transport of [logical, old]) await assert.rejects(transport.request({ operation: 'getRun', id: 'run_demo' }), { code: 'BACKEND_DISCONNECTED' });
  assert.throws(() => value.createLogicalObservationTransport(), { code: 'LIFECYCLE_CLOSED' });
});

test('fixed routes switch only snapshot/events, retain original resource routes and never fall back on 409', async () => {
  const seen = [], requests = [
    { operation: 'getRun', id: fixtures.snapshot.run.id, query: { tools_cursor: 'original', limit: 50 } },
    ...['listMessages', 'listInputs', 'listArtifacts'].map((operation) => ({ operation, id: 'original', query: { limit: 50 } })),
  ];
  const client = new BackendHttpTransport(binding, codec, { observationProtocol: 'logical-observation.v1', fetch: async (url, init) => {
    seen.push({ url, init }); return json(seen.length === 1 ? fixtures.snapshot : fixtures.http[requests[seen.length - 1].operation].response);
  } });
  for (const request of requests) await client.request(request);
  assert.deepEqual(seen.map(({ url }) => new URL(url).pathname), [
    `/logical-observation/v1/runs/${fixtures.snapshot.run.id}`, '/api/v2/sessions/original/messages', '/api/v2/runs/original/inputs', '/api/v2/runs/original/artifacts']);
  assert.ok(seen.every(({ init }) => init.method === 'GET' && init.headers.Authorization === `Bearer ${binding.token}`));
  await assert.rejects(client.request({ operation: 'getRun', id: '../private' }));
  await assert.rejects(client.request({ operation: 'getRun', id: 'original', query: { url: 'injected' } }));
  assert.equal(seen.length, 4); client.disconnect();
  let count = 0;
  const conflict = new BackendHttpTransport(binding, codec, { observationProtocol: 'logical-observation.v1', fetch: async () => {
    count += 1; return json({ error: { code: 'RUN_OBSERVATION_PROTOCOL_MISMATCH', message: 'Mode differs', retryable: false, details: {} } }, 409);
  } });
  await assert.rejects(conflict.request({ operation: 'getRun', id: 'original' }), { status: 409 });
  assert.equal(count, 1); conflict.disconnect();
});
