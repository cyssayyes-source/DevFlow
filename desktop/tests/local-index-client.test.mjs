import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import path from 'node:path';
import { test } from 'node:test';
import { LocalIndexClient } from '../dist/electron/main/backend/localIndexClient.js';
import { LocalIndexCodec } from '../dist/electron/main/backend/localIndexCodec.js';
import { DesktopLifecycleClient } from '../dist/electron/main/backend/lifecycleClient.js';
import { DesktopLifecycleCodec } from '../dist/electron/main/backend/lifecycleCodec.js';
import { offlineModelManifest } from '../dist/electron/main/offlineModel.generated.js';

export const binding = { host: '127.0.0.1', port: 45123, token: 'ac'.repeat(32) };
export const listening = (changes = {}) => ({ protocol_version: 1, launch_id: 'launch_one', instance_id: 'desktop_instance',
  host: binding.host, port: binding.port, phase: 'listening',
  versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 },
  capabilities: ['local-index.v1'], compatible: true, proof: 'c'.repeat(64), ...changes });
export const document = (changes = {}) => ({ contract_version: 'local-index.v1', instance_id: 'desktop_instance', status: {
  enabled: false, model_ready: false, model_error_code: null, configuration_revision: 0, model_profile_sha256: null,
  model_selected: false, settings_revision: 0,
  provisioning: { enabled_by_default: false, download_required_if_missing: true, download_requires_confirmation: true,
    download_size_bytes: 252139978, model: offlineModelManifest.model, repository: offlineModelManifest.repository,
    revision: offlineModelManifest.revision, weight_file: 'model_optimized.onnx', required_files: Object.keys(offlineModelManifest.files),
    accepted_paths: ['model_directory', 'weight_file'], runtime_network: false },
  download: { phase: 'idle', file: null, received_bytes: 0, total_bytes: 252139978, error_code: null }, ...changes,
} });
const raw = (body, status = 200, headers = {}) => new Response(body, { status,
  headers: { 'content-type': 'application/json', 'cache-control': 'no-store', ...headers } });
const json = (body) => raw(JSON.stringify(body));
const make = (fetch, options = {}) => new LocalIndexClient(binding, listening(), { fetch, ...options });
const gate = () => { let resolve; const promise = new Promise((yes) => { resolve = yes; }); return { promise, resolve }; };

test('verified binding/capability required; original lifecycle retains and retires its client', async () => {
  for (const change of [{ token: 'private' }, { port: 1 }, { host: 'localhost' }, { injected: true }]) {
    assert.throws(() => new LocalIndexClient({ ...binding, ...change }, listening()), { code: 'INDEX_BINDING_INVALID' });
  }
  assert.throws(() => new LocalIndexClient(binding, listening({ capabilities: [] })), { code: 'INDEX_CAPABILITY_UNAVAILABLE' });
  const owner = new LocalIndexClient(binding, listening({ protocol_version: 2,
    capabilities: ['desktop.owner_watch', 'local-index.v1'], owner_watch: { transport: 'inherited_pipe', descriptor: 3, verified: true } }));
  owner.retire(); await assert.rejects(owner.status(), { code: 'INDEX_CLOSED' });
  const lifecycle = new DesktopLifecycleClient(binding, listening(), new DesktopLifecycleCodec(), { fetch: async () => json(document()) });
  const client = lifecycle.createLocalIndexClient();
  assert.equal(lifecycle.createLocalIndexClient(), client);
  await client.status(); lifecycle.retire();
  await assert.rejects(client.status(), { code: 'INDEX_CLOSED' });
  assert.throws(() => lifecycle.createLocalIndexClient(), { code: 'LIFECYCLE_CLOSED' });
});

test('actual loopback HTTP uses three fixed authenticated management routes and exact original instance/CAS', async () => {
  const seen = []; let state = document();
  const server = createServer(async (request, response) => {
    const chunks = []; for await (const chunk of request) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks)); seen.push({ url: request.url, method: request.method, headers: request.headers, body });
    if (request.url.endsWith('/select-model')) state = document({ model_selected: true, settings_revision: 1 });
    if (request.url.endsWith('/set-enabled')) state = document({ model_selected: true, enabled: true, model_ready: true, settings_revision: 2 });
    response.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }); response.end(JSON.stringify(state));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port, client = new LocalIndexClient({ ...binding, port }, listening({ port }));
  try {
    await client.status(); const directory = path.resolve('trusted-native-selection');
    await client.selectModel(directory, 0); await client.setEnabled(true, 1);
    assert.deepEqual(seen.map((item) => item.url), ['/local-index/v1/status', '/local-index/v1/select-model', '/local-index/v1/set-enabled']);
    assert.ok(seen.every((item) => item.method === 'POST' && item.headers.authorization === `Bearer ${binding.token}` && !item.headers.cookie));
    assert.deepEqual(seen.map((item) => item.body), [{ instance_id: 'desktop_instance' },
      { instance_id: 'desktop_instance', native_selected_path: directory, expected_settings_revision: 0 },
      { instance_id: 'desktop_instance', enabled: true, expected_settings_revision: 1 }]);
  } finally { client.retire(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); }
});

test('strict schema rejects duplicate JSON, fractional counters, invalid UTF8 and inconsistent progress/readiness', () => {
  const codec = new LocalIndexCodec(), bytes = JSON.stringify(document());
  assert.deepEqual(codec.decode('StatusResult', Buffer.from(bytes)), document());
  const malformed = [Buffer.from(bytes.replace('"settings_revision":0', '"settings_revision":0,"settings_revision":0')),
    Buffer.from(bytes.replace('"settings_revision":0', '"settings_revision":0.0')),
    Buffer.from(bytes.replace('"settings_revision":0', '"settings_revision":9007199254740992')),
    Buffer.from([0xff]), Buffer.from(JSON.stringify(document({ model_ready: true }))),
    Buffer.from(JSON.stringify(document({ download: { ...document().status.download, received_bytes: 252139979 } })))];
  for (const input of malformed) assert.throws(() => codec.decode('StatusResult', input), { code: 'INDEX_INVALID_DOCUMENT' });
});

test('redirects, unsafe headers, oversized bodies and arbitrary server error text fail without retry', async () => {
  for (const [reply, code] of [
    [() => raw('', 302, { location: 'https://other.example/' }), 'INDEX_REDIRECT_REJECTED'],
    [() => raw(JSON.stringify(document()), 200, { 'cache-control': 'public' }), 'INDEX_INVALID_RESPONSE'],
    [() => raw(JSON.stringify(document()), 200, { 'content-type': 'text/plain' }), 'INDEX_INVALID_RESPONSE'],
    [() => raw('x'.repeat(32769)), 'INDEX_LIMIT_EXCEEDED'],
    [() => raw('{}', 200, { 'content-length': '32769' }), 'INDEX_LIMIT_EXCEEDED'],
    [() => raw('{"error_code":"PRIVATE_PATH_SECRET"}', 503), 'INDEX_INVALID_RESPONSE'],
    [() => raw('{"error_code":"INDEX_SETTINGS_REVISION_CONFLICT"}', 409), 'INDEX_SETTINGS_REVISION_CONFLICT'],
  ]) {
    let calls = 0; const client = make(async () => { calls++; return reply(); });
    await assert.rejects(client.status(), { code }); assert.equal(calls, 1); client.retire();
  }
});

test('changed instance, stale response and mismatched mutation evidence are rejected', async () => {
  const foreign = document(); foreign.instance_id = 'foreign';
  const client = make(async () => json(foreign));
  await assert.rejects(client.status(), { code: 'INDEX_EVIDENCE_MISMATCH' }); client.retire();
  const responses = [document({ settings_revision: 2 }), document({ settings_revision: 1 })];
  const stale = make(async () => json(responses.shift())); await stale.status();
  await assert.rejects(stale.status(), { code: 'INDEX_EVIDENCE_MISMATCH' }); stale.retire();
  const mutation = make(async () => json(document({ settings_revision: 1 })));
  await assert.rejects(mutation.setEnabled(true, 0), { code: 'INDEX_EVIDENCE_MISMATCH' });
  await assert.rejects(mutation.selectModel(path.resolve('native-model'), 0), { code: 'INDEX_EVIDENCE_MISMATCH' });
  await assert.rejects(mutation.selectModel('relative-model', 0), { code: 'INDEX_INVALID_DOCUMENT' }); mutation.retire();
});

test('cancellation joins original body drain and timeout cancels a late fetch response without retry', async () => {
  const entered = gate(), released = gate(), abort = new AbortController(); let cancelled = 0;
  const client = make(async () => raw(new ReadableStream({ pull() { entered.resolve(); }, cancel() { cancelled++; return released.promise; } })));
  let finished = false;
  const request = client.status(abort.signal).finally(() => { finished = true; });
  const rejection = assert.rejects(request, { code: 'INDEX_CANCELLED' });
  await entered.promise; abort.abort(); await new Promise((resolve) => setImmediate(resolve));
  assert.equal(finished, false); released.resolve(); await rejection; assert.equal(cancelled, 1); client.retire();
  const late = gate(); let lateCancelled = 0, calls = 0;
  const timeout = make(async () => { calls++; await late.promise; return raw(new ReadableStream({ cancel() { lateCancelled++; } })); }, { requestTimeoutMs: 10 });
  await assert.rejects(timeout.status(), { code: 'INDEX_TIMEOUT' }); late.resolve();
  await new Promise((resolve) => setImmediate(resolve)); assert.equal(lateCancelled, 1); assert.equal(calls, 1); timeout.retire();
});
