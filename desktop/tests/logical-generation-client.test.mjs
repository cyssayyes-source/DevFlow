import assert from 'node:assert/strict';
import { getEventListeners } from 'node:events';
import { createServer } from 'node:http';
import { inspect } from 'node:util';
import { test } from 'node:test';
import { DesktopGenerationClient, LogicalDesktopGenerationClient } from '../dist/electron/main/backend/generationClient.js';
import { DesktopLifecycleClient } from '../dist/electron/main/backend/lifecycleClient.js';
import { OwnerHandshakeCodec } from '../dist/electron/main/backend/ownerHandshakeCodec.js';
import { documents } from './logical-generation-fixtures.mjs';
import { documents as legacy, run } from './generation-fixtures.mjs';

const token = 'ab'.repeat(32), marker = 'FAKE_LOGICAL_SECRET!';
const binding = { host: '127.0.0.1', port: 45123, token };
const listening = (changes = {}) => ({ protocol_version: 2, launch_id: 'launch_one', instance_id: 'desktop_instance',
  host: binding.host, port: binding.port, phase: 'listening', versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 },
  capabilities: ['desktop.owner_watch', 'desktop-generation.v2'], owner_watch: { transport: 'inherited_pipe', descriptor: 3, verified: true },
  compatible: true, proof: 'c'.repeat(64), ...changes });
const json = (value, status = 200) => new Response(JSON.stringify(value), { status,
  headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } });
const confirmed = (changes = {}) => ({ ...documents().GenerationStatus, state: 'consumed', confirmable: false, run: run(),
  credential_state: 'installed', authorization: 'active', confirmation_id: 'confirmation_one',
  worker_state: 'finished', execution: 'started', ...changes });
const confirmRequest = () => ({ ...documents().ConfirmRequest, secret: marker });
const automatic = (value) => {
  const { source_message_ids: _explicitSources, ...request } = value.request;
  return { ...value, contract_version: 'desktop-generation.v3',
    request: { ...request, contract_version: 'logical-run.v2', history_selection: 'automatic.v1' } };
};
const client = (fetch, options = {}) => new LogicalDesktopGenerationClient(binding, listening(), { fetch, ...options });

test('logical client requires its own authenticated capability and remains separately cached until lifecycle retirement', () => {
  for (const capabilities of [[], ['desktop-generation.v1'], ['run.observe', 'run.control'], ['desktop-profiles.v1']]) {
    const lifecycle = new DesktopLifecycleClient(binding, listening({ capabilities: ['desktop.owner_watch', ...capabilities] }), new OwnerHandshakeCodec());
    assert.throws(() => lifecycle.createLogicalGenerationClient(), { code: 'GENERATION_CAPABILITY_UNAVAILABLE' });
    lifecycle.close();
  }
  assert.throws(() => new DesktopGenerationClient(binding, listening()), { code: 'GENERATION_CAPABILITY_UNAVAILABLE' });
  for (const key of ['api', 'event', 'hitl', 'question', 'tools', 'graph']) {
    assert.throws(() => new LogicalDesktopGenerationClient(binding, listening({ versions: { ...listening().versions, [key]: 9 } })),
      { code: 'GENERATION_PROTOCOL_INCOMPATIBLE' });
  }
  const lifecycle = new DesktopLifecycleClient(binding, listening({ capabilities: [...listening().capabilities, 'desktop-generation.v1'] }),
    new OwnerHandshakeCodec());
  const logical = lifecycle.createLogicalGenerationClient(), historical = lifecycle.createGenerationClient();
  assert.equal(logical, lifecycle.createLogicalGenerationClient());
  assert.notEqual(logical, historical);
  assert.equal(inspect(logical).includes(token), false);
  lifecycle.retire();
  assert.throws(() => lifecycle.createLogicalGenerationClient(), { code: 'LIFECYCLE_CLOSED' });
});

test('real loopback transport uses only the four v2 POSTs, original loop count and one secret upload', async () => {
  const seen = [];
  const server = createServer(async (request, response) => {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks));
    seen.push({ path: request.url, method: request.method, authorization: request.headers.authorization, body });
    const result = request.url.endsWith('/prepare') ? documents().PreparedGeneration : request.url.endsWith('/revoke')
      ? confirmed({ authorization: 'revoked', credential_state: 'blocked' }) : confirmed();
    response.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
    response.end(JSON.stringify(result));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  const value = new LogicalDesktopGenerationClient({ ...binding, port }, listening({ port }));
  try {
    assert.deepEqual(await value.prepare(documents().PrepareRequest), documents().PreparedGeneration);
    assert.deepEqual(await value.confirm(confirmRequest()), confirmed());
    assert.deepEqual(await value.resolve(documents().ResolveRequest), confirmed());
    const revoke = { ...documents().RevokeRequest, expected_run_version: 9 };
    assert.deepEqual((await value.revoke(revoke)).run, run());
    await assert.rejects(value.confirm(confirmRequest()), { code: 'GENERATION_CONFIRM_ALREADY_ATTEMPTED' });
    assert.deepEqual(seen.map((item) => item.path), ['prepare', 'confirm', 'resolve', 'revoke'].map((name) => `/desktop-generation/v2/${name}`));
    assert.ok(seen.every((item) => item.method === 'POST' && item.authorization === `Bearer ${token}`));
    assert.deepEqual(seen.map((item) => item.body), [documents().PrepareRequest, confirmRequest(), documents().ResolveRequest, revoke]);
    assert.equal(seen.filter((item) => 'secret' in item.body).length, 1);
    assert.equal('budget' in seen[0].body.request, false);
    assert.equal(inspect(value).includes(marker), false);
  } finally {
    value.close(); server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
});

test('automatic preparation negotiates v3 and uses the original v2 receipt operations', async () => {
  const request = automatic(documents().PrepareRequest);
  const prepared = automatic(documents().PreparedGeneration);
  const paths = [];
  const capabilities = [...listening().capabilities, 'desktop-generation.v3'];
  const value = new LogicalDesktopGenerationClient(binding, listening({ capabilities }), {
    fetch: async (url, init) => {
      paths.push(new URL(url).pathname);
      if (url.endsWith('/prepare')) {
        assert.deepEqual(JSON.parse(init.body), request);
        return json(prepared);
      }
      return json(confirmed());
    },
  });
  assert.deepEqual(await value.prepare(request), prepared);
  assert.deepEqual(await value.confirm(confirmRequest()), confirmed());
  assert.deepEqual(await value.resolve(documents().ResolveRequest), confirmed());
  assert.deepEqual(paths, ['/desktop-generation/v3/prepare', '/desktop-generation/v2/confirm', '/desktop-generation/v2/resolve']);
  await assert.rejects(client(async () => assert.fail('Unnegotiated request dispatched')).prepare(request),
    { code: 'GENERATION_CAPABILITY_UNAVAILABLE' });
  await assert.rejects(value.prepare({ ...request, request: { ...request.request, source_message_ids: [] } }),
    { code: 'GENERATION_INVALID_DOCUMENT' });
  await assert.rejects(value.prepare({ ...request, contract_version: 'desktop-generation.v2' }),
    { code: 'GENERATION_INVALID_DOCUMENT' });
  value.close();
});

test('logical request validation precedes dispatch and legacy or substituted responses never become prepared handles', async () => {
  let calls = 0;
  const value = client(async () => { calls += 1; return json(documents().PreparedGeneration); });
  for (const request of [legacy().PrepareRequest, { ...documents().PrepareRequest, contract_version: 'desktop-generation.v1' },
    { ...documents().PrepareRequest, request: { ...documents().PrepareRequest.request, budget: legacy().PrepareRequest.request.budget } }]) {
    await assert.rejects(value.prepare(request), { code: 'GENERATION_INVALID_DOCUMENT' });
  }
  assert.equal(calls, 0);
  await assert.rejects(client(async () => json(legacy().PreparedGeneration)).prepare(documents().PrepareRequest),
    { code: 'GENERATION_INVALID_RESPONSE' });
  for (const change of [
    (v) => { v.request.execution_limits.max_loops += 1; },
    (v) => { v.idempotency_key = 'other'; }, (v) => { v.session_id = 'other'; },
    (v) => { v.request.text = 'other'; },
    (v) => { v.request.model.configuration_ref = 'other'; v.provider_binding.config_id = 'other'; },
  ]) {
    const response = documents().PreparedGeneration; change(response);
    await assert.rejects(client(async () => json(response)).prepare(documents().PrepareRequest), { code: 'GENERATION_EVIDENCE_MISMATCH' });
  }
  const original = documents().PrepareRequest;
  assert.deepEqual(await client(async () => {
    original.request.execution_limits.max_loops = 99;
    return json(documents().PreparedGeneration);
  }).prepare(original), documents().PreparedGeneration);
});

test('unknown confirmation stays resolve-only across errors, timeouts, changed IDs and changed digests', async () => {
  for (const mode of ['network', 'timeout', 'protocol']) {
    let uploads = 0, resolutions = 0;
    const value = client(async (url) => {
      if (url.endsWith('/resolve')) { resolutions += 1; return json(documents().GenerationStatus); }
      uploads += 1;
      if (mode === 'network') throw new Error(marker);
      if (mode === 'timeout') return new Promise(() => {});
      return json({ error_code: 'GENERATION_PROTOCOL_MISMATCH' }, 409);
    }, { requestTimeoutMs: 20 });
    await assert.rejects(value.confirm(confirmRequest()), { code: mode === 'network' ? 'GENERATION_NETWORK_ERROR'
      : mode === 'timeout' ? 'GENERATION_TIMEOUT' : 'GENERATION_PROTOCOL_MISMATCH' });
    assert.equal((await value.resolve(documents().ResolveRequest)).confirmable, true);
    for (const request of [confirmRequest(), { ...confirmRequest(), confirmation_id: 'replacement' },
      { ...confirmRequest(), intent: { ...confirmRequest().intent, sha256: 'f'.repeat(64) } }]) {
      await assert.rejects(value.confirm(request), { code: 'GENERATION_CONFIRM_ALREADY_ATTEMPTED' });
    }
    assert.deepEqual([uploads, resolutions], [1, 1]);
    value.close();
  }
});

test('logical statuses retain exact intent and confirmation identity, independent of current Run state', async () => {
  for (const operation of ['confirm', 'resolve', 'revoke']) for (const field of ['instance_id', 'intent_id', 'sha256', 'confirmation_scope']) {
    const result = confirmed(); result.intent[field] = field === 'sha256' ? 'f'.repeat(64) : 'foreign';
    const request = documents()[{ confirm: 'ConfirmRequest', resolve: 'ResolveRequest', revoke: 'RevokeRequest' }[operation]];
    await assert.rejects(client(async () => json(result))[operation](request), { code: 'GENERATION_EVIDENCE_MISMATCH' });
  }
  await assert.rejects(client(async () => json(confirmed({ confirmation_id: 'foreign' }))).confirm(confirmRequest()),
    { code: 'GENERATION_EVIDENCE_MISMATCH' });
  const historical = confirmed({ authorization: 'revoked', credential_state: 'unavailable', execution: 'unavailable' });
  assert.equal((await client(async () => json(historical)).resolve(documents().ResolveRequest)).run.status, 'queued');
});

test('logical responses retain sanitized envelopes and byte, redirect and JSON refusal', async () => {
  for (const [status, body, expected] of [
    [409, { error_code: 'GENERATION_PROTOCOL_MISMATCH' }, 'GENERATION_PROTOCOL_MISMATCH'],
    [413, { protocol_version: 1, error_code: 'PAYLOAD_TOO_LARGE' }, 'PAYLOAD_TOO_LARGE'],
    [409, { error_code: 'GENERATION_PROTOCOL_MISMATCH', secret: marker }, 'GENERATION_INVALID_RESPONSE'],
    [409, { error_code: marker }, 'GENERATION_INVALID_RESPONSE'],
  ]) await assert.rejects(client(async () => json(body, status)).resolve(documents().ResolveRequest), (error) => {
    assert.equal(error.code, expected); assert.equal(inspect(error).includes(marker), false); return true;
  });
  for (const [response, expected] of [
    [new Response(' '.repeat(262145), { headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } }), 'GENERATION_LIMIT_EXCEEDED'],
    [new Response('', { status: 307 }), 'GENERATION_REDIRECT_REJECTED'],
    [new Response('{"error_code":"one","error_code":"two"}', { headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } }), 'GENERATION_INVALID_RESPONSE'],
  ]) await assert.rejects(client(async () => response).resolve(documents().ResolveRequest), { code: expected });
});

test('retiring the original lifecycle drains both versioned clients and removes external abort listeners', async () => {
  let calls = 0, cancellations = 0;
  const lifecycle = new DesktopLifecycleClient(binding,
    listening({ capabilities: [...listening().capabilities, 'desktop-generation.v1'] }), new OwnerHandshakeCodec(), {
      fetch: async () => { calls += 1; return new Response(new ReadableStream({ cancel() { cancellations += 1; } }), {
        headers: { 'content-type': 'application/json', 'cache-control': 'no-store' },
      }); },
    });
  const signal = new AbortController();
  const clients = [lifecycle.createGenerationClient(), lifecycle.createLogicalGenerationClient()];
  const results = clients.map((value) => assert.rejects(value.resolve(documents().ResolveRequest, signal.signal), { code: 'GENERATION_CLOSED' }));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(getEventListeners(signal.signal, 'abort').length, 2);
  lifecycle.retire();
  await Promise.all(results);
  assert.equal(getEventListeners(signal.signal, 'abort').length, 0);
  assert.deepEqual([calls, cancellations], [2, 2]);
});
