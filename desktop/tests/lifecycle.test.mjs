import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import { execFileSync, spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { once, getEventListeners } from 'node:events';
import { createServer } from 'node:http';
import path from 'node:path';
import { PassThrough, Writable } from 'node:stream';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { DesktopLifecycleCodec, LifecycleError, canonicalLifecycleJson } from '../dist/electron/main/backend/lifecycleCodec.js';
import { LifecycleHandshakeDecoder, StartupHandshake, encodeLifecycleHandshake } from '../dist/electron/main/backend/lifecycleHandshake.js';
import { lifecycleSchema, lifecycleSourceHashes } from '../dist/electron/main/backend/lifecycleContracts.generated.js';

const root = fileURLToPath(new URL('../../', import.meta.url));
const desktop = path.join(root, 'desktop');
const candidate = path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python');
const pythonOptions = { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: [path.join(root, 'backend/src'), root].join(path.delimiter), PYTHONUTF8: '1' }, maxBuffer: 16 * 1024 * 1024 };
const codec = new DesktopLifecycleCodec();
const versions = { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 };
const supported = Object.fromEntries(Object.entries(versions).map(([key, version]) => [key, [version]]));
const clone = (value) => structuredClone(value);
const ready = (changes = {}) => ({ protocol_version: 1, instance_id: 'instance_one', phase: 'ready', health: 'healthy',
  health_revision: 1, compatible: true, admission_open: true, reason_code: null, ...changes });
const drain = (value) => Object.fromEntries(['graph_writers_stopped', 'model_requests_stopped', 'processes_stopped',
  'reservations_settled', 'business_flushed', 'checkpoint_flushed', 'artifacts_flushed'].map((key) => [key, value]));
const stopping = (safe = false, changes = {}) => ({ protocol_version: 1, instance_id: 'instance_one', request_id: 'shutdown_one',
  phase: safe ? 'safe_to_exit' : 'draining', safe_to_exit: safe,
  active_runs: safe ? [] : [{ run_id: 'run_waiting', status: 'waiting_input', pause_status: 'paused' }],
  drain: drain(safe), evidence_refs: safe ? ['evidence_one'] : [], ...changes });
const jsonResponse = (body, changes = {}) => new Response(JSON.stringify(body), {
  status: 200, headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }, ...changes,
});

function listening(request, changes = {}) {
  const response = { protocol_version: 1, launch_id: request.launch_id, instance_id: 'instance_one', host: '127.0.0.1',
    port: 23456, phase: 'listening', versions: clone(versions), capabilities: ['run.control'], compatible: true, ...changes };
  delete response.proof;
  response.proof = createHmac('sha256', Buffer.from(request.token, 'hex')).update('devflow-desktop-listening-v1\0')
    .update(canonicalLifecycleJson(response)).digest('hex');
  return response;
}

function pipes(reply = listening, { peer = () => true, writeResponse, delayWrite = false } = {}) {
  const output = new PassThrough();
  let request;
  const chunks = [];
  const input = new Writable({
    write(chunk, _encoding, callback) {
      chunks.push(Buffer.from(chunk));
      if (!delayWrite) callback();
      else setTimeout(callback, 20);
    },
    final(callback) {
      const bytes = Buffer.concat(chunks);
      request = codec.decode('StartupRequest', bytes.subarray(4));
      assert.equal(bytes.readUInt32BE(0), bytes.length - 4);
      const frame = encodeLifecycleHandshake('Listening', reply(request));
      if (writeResponse) writeResponse(output, frame);
      else output.end(frame);
      callback();
    },
  });
  return { input, output, verifyChild: peer, get request() { return request; } };
}

async function client(options = {}, reply = listening) {
  const channels = pipes(reply);
  const value = await new StartupHandshake(supported, ['run.control']).exchange(channels, options);
  return { client: value, request: channels.request };
}

test('lifecycle bundle is reproducible and uses the independent authoritative schema', async () => {
  execFileSync(process.execPath, ['scripts/generate-lifecycle-contracts.mjs', '--check'], { cwd: desktop, encoding: 'utf8' });
  const source = JSON.parse(await readFile(path.join(root, 'contracts/schemas/desktop-v1/desktop.schema.json'), 'utf8'));
  assert.deepEqual(lifecycleSchema, source);
  assert.ok(lifecycleSourceHashes['contracts/desktop_v1.py']);
});

test('strict codec and Python accept the same lifecycle facts and reject inconsistent evidence', () => {
  const page = { protocol_version: 1, run_id: 'run_one', artifact_id: 'projection_one', sha256: 'a'.repeat(64),
    classification: 'redacted_projection', size_bytes: 7, offset: 0, next_offset: 2, total_code_points: 3,
    text: 'a\u{1f600}', truncated: true, projection_rule_version: 1 };
  const cases = [
    { kind: 'Readiness', value: ready() }, { kind: 'ShutdownStatus', value: stopping() },
    { kind: 'ShutdownStatus', value: stopping(true) }, { kind: 'ProjectionPage', value: page },
    ...[{ health: 'reconciling' }, { compatible: false }, { phase: 'reconciling' }, { reason_code: 'ERROR' },
      { health_revision: true }, { secret: 'must-not-be-accepted' }].map((changes) => ({ kind: 'Readiness', value: ready(changes) })),
    ...Object.keys(drain(true)).map((key) => ({ kind: 'ShutdownStatus', value: stopping(true, { drain: { ...drain(true), [key]: false } }) })),
    ...[{ evidence_refs: [] }, { phase: 'draining' }, { safe_to_exit: false }, { drain: { ...drain(true), processes_stopped: 1 } },
      { active_runs: [{ run_id: 'r', status: 'waiting_approval', pause_status: 'paused' }] }]
      .map((changes) => ({ kind: 'ShutdownStatus', value: stopping(true, changes) })),
    ...[{ next_offset: 3 }, { text: '' }, { truncated: false }, { classification: 'restricted_raw' }, { total_code_points: 1 }]
      .map((changes) => ({ kind: 'ProjectionPage', value: { ...page, ...changes } })),
    { kind: 'ShutdownStatus', value: stopping(false, { active_runs: [stopping().active_runs[0], stopping().active_runs[0]] }) },
  ];
  const script = 'import json,sys\nfrom contracts.desktop_v1 import validate_desktop\nfrom contracts.validation import ContractError\nresult=[]\nfor entry in json.load(sys.stdin):\n try:\n  validate_desktop(entry["kind"],entry["value"]);result.append(True)\n except ContractError:result.append(False)\njson.dump(result,sys.stdout)';
  const expected = JSON.parse(execFileSync(python, ['-c', script], { ...pythonOptions, input: JSON.stringify(cases) }));
  cases.forEach((entry, index) => {
    let accepted = true;
    try { codec.validate(entry.kind, entry.value); } catch { accepted = false; }
    assert.equal(accepted, expected[index], JSON.stringify(entry));
    assert.equal(accepted, index < 4);
  });
});

test('lifecycle JSON rejects duplicate members, unsafe numbers, BOM and invalid UTF-8', () => {
  for (const body of [Buffer.from('{"api":1,"api":2}'), Buffer.from('9007199254740992'), Buffer.from('\ufeff{}'),
    Buffer.from([0xff]), Buffer.from('{/*x*/}'), Buffer.from('"\\ud800"')]) {
    assert.throws(() => codec.decode('Versions', body), { code: 'LIFECYCLE_INVALID_DOCUMENT' });
  }
});

test('wire integer spellings agree with Python, including nested version lists and projection offsets', () => {
  const request = { run_id: 'r', artifact_id: 'a', sha256: 'a'.repeat(64), offset: 0, limit: 1 };
  const cases = [
    ['Readiness', JSON.stringify(ready()), '"health_revision":1'],
    ['Readiness', JSON.stringify(ready()), '"protocol_version":1'],
    ['Versions', JSON.stringify(versions), '"api":2'],
    ['SupportedVersions', JSON.stringify(supported), '"api":[2'],
    ['ProjectionReadRequest', JSON.stringify(request), '"offset":0'],
    ['ProjectionReadRequest', JSON.stringify(request), '"limit":1'],
    ['Error', '{"protocol_version":1,"error_code":"NOT_FOUND"}', '"protocol_version":1'],
  ].flatMap(([kind, document, original]) => ['', '.0', 'e0', '.000e+0'].map((suffix) => ({
    kind, document: document.replace(original, `${original}${suffix}`), accepted: suffix === '',
  })));
  const script = 'import json,sys\nfrom contracts.desktop_v1 import desktop_from_json\nfrom contracts.validation import ContractError\nresult=[]\nfor entry in json.load(sys.stdin):\n try:\n  desktop_from_json(entry["kind"],entry["document"].encode());result.append(True)\n except ContractError:result.append(False)\njson.dump(result,sys.stdout)';
  const expected = JSON.parse(execFileSync(python, ['-c', script], { ...pythonOptions, input: JSON.stringify(cases) }));
  cases.forEach((entry, index) => {
    assert.equal(expected[index], entry.accepted, entry.document);
    if (entry.accepted) assert.deepEqual(codec.decode(entry.kind, Buffer.from(entry.document)), JSON.parse(entry.document));
    else assert.throws(() => codec.decode(entry.kind, Buffer.from(entry.document)), { code: 'LIFECYCLE_INVALID_DOCUMENT' });
  });
});

test('framing supports bytewise delivery and rejects second frames, oversized payloads and incomplete EOF', () => {
  const request = { protocol_version: 1, launch_id: 'launch_one', token: 'ab'.repeat(32), supported_versions: supported, required_capabilities: ['run.control'] };
  const frame = encodeLifecycleHandshake('StartupRequest', request);
  const decoder = new LifecycleHandshakeDecoder();
  let body;
  for (const byte of frame) body = decoder.feed(Uint8Array.of(byte));
  decoder.finish();
  assert.deepEqual(codec.decode('StartupRequest', body), request);
  assert.throws(() => decoder.feed(frame), { code: 'HANDSHAKE_CLOSED' });
  for (const bad of [Buffer.alloc(4), Buffer.from([0, 0, 64, 1]), Buffer.concat([frame, Uint8Array.of(0)])]) {
    assert.throws(() => new LifecycleHandshakeDecoder().feed(bad), LifecycleError);
  }
  const incomplete = new LifecycleHandshakeDecoder();
  incomplete.feed(frame.subarray(0, 5));
  assert.throws(() => incomplete.finish(), { code: 'INCOMPLETE_HANDSHAKE' });
});

test('startup creates fresh private tokens and verifies the child before and after the dedicated pipe exchange', async () => {
  let checks = 0;
  const channels = pipes(listening, { peer: () => { checks += 1; return true; }, delayWrite: true });
  const startup = new StartupHandshake(supported, ['run.control']);
  assert.ok(!JSON.stringify(startup).includes('token'));
  const first = await startup.exchange(channels);
  const second = await client();
  assert.match(channels.request.token, /^[0-9a-f]{64}$/);
  assert.notEqual(channels.request.token, second.request.token);
  assert.notEqual(channels.request.launch_id, second.request.launch_id);
  assert.equal(checks, 2);
  assert.ok(!JSON.stringify(first).includes(channels.request.token));
  assert.equal(channels.input.destroyed, true);
  assert.equal(channels.output.destroyed, true);
  assert.equal(channels.output.listenerCount('data'), 0);
  await assert.rejects(startup.exchange(pipes()), { code: 'HANDSHAKE_CLOSED' });
  first.close(); second.client.close();
});

test('Python producer and JavaScript consumer agree on HMAC canonicalization for every signed field', async () => {
  const script = 'import json,sys\nfrom devflow.api.desktop import DesktopSession\nfrom devflow.runtime.health import HealthGate\nfrom contracts.desktop_v1 import desktop_to_json\nr=json.load(sys.stdin)\ns=DesktopSession(HealthGate(),object(),versions=r["versions"],capabilities=("run.control",))\njson.dump(s.accept_startup(desktop_to_json("StartupRequest",r["request"]),host="127.0.0.1",port=23456),sys.stdout)';
  const { client: connection } = await client({}, (request) => JSON.parse(execFileSync(python, ['-c', script], {
    ...pythonOptions, input: JSON.stringify({ request, versions }),
  })));
  assert.equal(connection.listening.compatible, true);
  connection.close();
  for (const changes of [{ port: 23457 }, { host: '[::1]' }, { launch_id: 'other' }, { instance_id: 'other' },
    { capabilities: [] }, { versions: { ...versions, graph: 2 } }, { compatible: false }, { proof: '00'.repeat(32) }]) {
    await assert.rejects(client({}, (request) => ({ ...listening(request), ...changes })), { code: 'HANDSHAKE_BINDING_MISMATCH' });
  }
});

test('valid incompatible handshake permits diagnostics but cannot create a frozen execution transport', async () => {
  const { client: connection } = await client({ fetch: async () => jsonResponse(ready({ phase: 'reconciling', compatible: false,
    admission_open: false, reason_code: 'PROTOCOL_INCOMPATIBLE' })) }, (request) => listening(request,
    { versions: { ...versions, hitl: 2 }, compatible: false }));
  assert.equal((await connection.readiness()).admission_open, false);
  assert.throws(() => connection.createBackendTransport(), { code: 'PROTOCOL_INCOMPATIBLE' });
  connection.close();
});

test('owned Python child exchanges one private stdin/stdout frame and stays alive after handshake EOF', async () => {
  const script = `import os,sys,time
from devflow.api.desktop import DesktopSession,HandshakeDecoder,encode_handshake
from devflow.runtime.health import HealthGate
decoder=HandshakeDecoder()
document=decoder.feed(sys.stdin.buffer.read())
decoder.finish()
session=DesktopSession(HealthGate(),object(),versions={"api":2,"event":2,"hitl":1,"question":1,"tools":2,"graph":1},capabilities=("run.control",))
reply=session.accept_startup(document,host="127.0.0.1",port=23456)
sys.stdout.buffer.write(encode_handshake("Listening",reply))
sys.stdout.buffer.flush()
os.close(1)
time.sleep(30)
`;
  const child = spawn(python, ['-c', script], { cwd: root, env: pythonOptions.env, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true });
  const exit = once(child, 'exit');
  child.stderr.resume();
  let connection;
  try {
    await once(child, 'spawn');
    connection = await new StartupHandshake(supported, ['run.control']).exchange({ input: child.stdin, output: child.stdout,
      verifyChild: () => Number.isInteger(child.pid) && child.exitCode === null && child.signalCode === null }, { handshakeTimeoutMs: null });
    assert.equal(connection.listening.compatible, true);
    assert.equal(child.exitCode, null);
    assert.equal(child.stdout.destroyed, true);
  } finally {
    connection?.close();
    if (child.exitCode === null && child.signalCode === null) child.kill();
    await exit;
  }
});

test('peer verification, handshake deadline and caller cancellation always close both pipes', async () => {
  let checks = 0;
  const lostPeer = pipes(listening, { peer: () => ++checks === 1 });
  await assert.rejects(new StartupHandshake(supported, []).exchange(lostPeer), { code: 'HANDSHAKE_PEER_UNVERIFIED' });
  assert.equal(lostPeer.input.destroyed, true);
  const stalled = { input: new PassThrough(), output: new PassThrough(), verifyChild: () => true };
  await assert.rejects(new StartupHandshake(supported, []).exchange(stalled, { handshakeTimeoutMs: 5 }), { code: 'HANDSHAKE_TIMEOUT' });
  assert.equal(stalled.output.destroyed, true);
  const controller = new AbortController();
  controller.abort();
  const cancelled = pipes();
  await assert.rejects(new StartupHandshake(supported, []).exchange(cancelled, { signal: controller.signal }), { code: 'HANDSHAKE_CANCELLED' });
  assert.equal(cancelled.input.destroyed, true);
});

test('handshake refuses extra output even after the first valid signed frame', async () => {
  const channels = pipes(listening, { writeResponse(output, frame) { output.write(frame); output.end(Uint8Array.of(0)); } });
  await assert.rejects(new StartupHandshake(supported, ['run.control']).exchange(channels), { code: 'HANDSHAKE_CLOSED' });
});

test('readiness preserves reconciling and checks instance, compatibility and monotonic health revision', async () => {
  let body = ready({ phase: 'reconciling', admission_open: false, reason_code: 'BACKEND_NOT_READY' });
  const { client: connection } = await client({ fetch: async () => jsonResponse(body) });
  assert.equal((await connection.readiness()).phase, 'reconciling');
  body = ready({ health_revision: 3 });
  assert.equal((await connection.readiness()).admission_open, true);
  for (const changes of [{ instance_id: 'foreign' }, { health_revision: 2 },
    { compatible: false, phase: 'reconciling', admission_open: false, reason_code: 'PROTOCOL_INCOMPATIBLE' }]) {
    body = ready(changes);
    await assert.rejects(connection.readiness(), { code: 'LIFECYCLE_EVIDENCE_MISMATCH' });
  }
  connection.close();
});

test('shutdown retains its request ID after unknown network acceptance and never changes an accepted request', async () => {
  const requests = [];
  let fail = true;
  const { client: connection } = await client({ fetch: async (url, init) => {
    requests.push({ url, init });
    if (fail) throw new Error('private transport diagnostic');
    return jsonResponse(stopping());
  } });
  await assert.rejects(connection.requestShutdown('shutdown_one'), { code: 'LIFECYCLE_NETWORK_ERROR' });
  await assert.rejects(connection.requestShutdown('other'), { code: 'SHUTDOWN_ALREADY_REQUESTED' });
  fail = false;
  assert.equal((await connection.requestShutdown('shutdown_one')).safe_to_exit, false);
  assert.equal(requests.length, 2);
  for (const request of requests) assert.equal(JSON.parse(Buffer.from(request.init.body).toString()).request_id, 'shutdown_one');
  connection.close();
});

test('managed exit requires all seven drain facts and binds both instance and original shutdown request', async () => {
  let body = stopping();
  const { client: connection } = await client({ fetch: async () => jsonResponse(body) });
  assert.equal((await connection.requestShutdown('shutdown_one')).active_runs[0].pause_status, 'paused');
  body = stopping(true, { instance_id: 'foreign' });
  await assert.rejects(connection.shutdownStatus(), { code: 'LIFECYCLE_EVIDENCE_MISMATCH' });
  body = stopping(true, { request_id: 'foreign' });
  await assert.rejects(connection.shutdownStatus(), { code: 'LIFECYCLE_EVIDENCE_MISMATCH' });
  for (const key of Object.keys(drain(true))) {
    body = stopping(true, { drain: { ...drain(true), [key]: false } });
    await assert.rejects(connection.shutdownStatus(), { code: 'LIFECYCLE_INVALID_DOCUMENT' });
  }
  body = stopping(true);
  assert.equal((await connection.shutdownStatus()).safe_to_exit, true);
  body = stopping();
  await assert.rejects(connection.shutdownStatus(), { code: 'LIFECYCLE_EVIDENCE_MISMATCH' });
  connection.close();
});

test('shutdown dispatch excludes concurrent POSTs and stale readiness cannot reopen the client', async () => {
  let release;
  const pending = new Promise((resolve) => { release = resolve; });
  const { client: connection } = await client({ fetch: async (_url, init) => init.method === 'POST' ? pending : jsonResponse(ready()) });
  const stop = connection.requestShutdown('shutdown_one');
  await assert.rejects(connection.requestShutdown('shutdown_one'), { code: 'LIFECYCLE_BUSY' });
  await assert.rejects(connection.readiness(), { code: 'LIFECYCLE_EVIDENCE_MISMATCH' });
  release(jsonResponse(stopping()));
  await stop;
  connection.close();
});

test('projection reads bind immutable identity/hash/offset and preserve Unicode code-point pagination', async () => {
  const request = { run_id: 'run_one', artifact_id: 'projection_one', sha256: 'a'.repeat(64), offset: 0, limit: 2 };
  let page = { protocol_version: 1, ...request, classification: 'redacted_projection', size_bytes: 7,
    next_offset: 2, total_code_points: 3, text: 'a\u{1f600}', truncated: true, projection_rule_version: 1 };
  delete page.limit;
  const urls = [];
  const { client: connection } = await client({ fetch: async (url) => { urls.push(url); return jsonResponse(page); } });
  assert.equal((await connection.readProjection(request)).next_offset, 2);
  assert.ok(urls[0].includes('/desktop/v1/runs/run_one/projections/projection_one?sha256='));
  for (const changes of [{ run_id: 'foreign' }, { artifact_id: 'foreign' }, { sha256: 'b'.repeat(64) }]) {
    page = { ...page, ...changes };
    await assert.rejects(connection.readProjection(request), { code: 'LIFECYCLE_EVIDENCE_MISMATCH' });
  }
  await assert.rejects(connection.readProjection({ ...request, path: 'C:/secret' }), { code: 'LIFECYCLE_INVALID_DOCUMENT' });
  connection.close();
});

test('lifecycle HTTP rejects redirects, missing no-store, bad media, invalid UTF-8 and acceptance-only responses', async () => {
  const responses = [
    () => new Response(null, { status: 302, headers: { location: 'https://example.com' } }),
    () => jsonResponse(ready(), { status: 202 }),
    () => jsonResponse(ready(), { headers: { 'content-type': 'application/json' } }),
    () => jsonResponse(ready(), { headers: { 'content-type': 'text/plain', 'cache-control': 'no-store' } }),
    () => new Response(Uint8Array.of(0xff), { headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } }),
    () => jsonResponse(ready(), { headers: { 'content-type': 'application/json', 'cache-control': 'no-store', 'content-length': '999999999' } }),
  ];
  for (const response of responses) {
    const { client: connection } = await client({ fetch: async () => response() });
    await assert.rejects(connection.readiness(), LifecycleError);
    connection.close();
  }
});

test('HTTP errors require the authoritative code/status pair and never expose peer diagnostics', async () => {
  for (const [status, codes] of Object.entries(lifecycleSchema['x-devflow-http'].error_statuses)) {
    for (const code of codes) {
      const { client: connection } = await client({ fetch: async () => jsonResponse({ protocol_version: 1, error_code: code }, { status: Number(status) }) });
      await assert.rejects(connection.readiness(), { code });
      connection.close();
    }
  }
  for (const response of [
    () => jsonResponse({ protocol_version: 1, error_code: 'NOT_FOUND' }, { status: 503 }),
    () => jsonResponse({ protocol_version: 1, error_code: 'UNPUBLISHED' }, { status: 503 }),
    () => jsonResponse({ protocol_version: 1, error_code: 'SERVICE_UNAVAILABLE', message: 'private diagnostic' }, { status: 503 }),
    () => jsonResponse({ protocol_version: 1, error_code: 'SERVICE_UNAVAILABLE' }, { status: 502 }),
    () => jsonResponse({ protocol_version: 1, error_code: 'SERVICE_UNAVAILABLE' }, { status: 503, headers: { 'content-type': 'application/json' } }),
    () => jsonResponse({ protocol_version: 1, error_code: 'SERVICE_UNAVAILABLE' }),
  ]) {
    const { client: connection } = await client({ fetch: async () => response() });
    await assert.rejects(connection.readiness(), (error) => error instanceof LifecycleError
      && ['LIFECYCLE_INVALID_RESPONSE', 'LIFECYCLE_INVALID_DOCUMENT'].includes(error.code));
    connection.close();
  }
});

test('request timeout and cancellation release readers/listeners; close invalidates derived transports', async () => {
  let cancelled = 0;
  const stalled = () => new Response(new ReadableStream({ cancel() { cancelled += 1; } }),
    { headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } });
  const { client: timeoutClient } = await client({ requestTimeoutMs: 5, fetch: async () => stalled() });
  await assert.rejects(timeoutClient.readiness(), { code: 'LIFECYCLE_TIMEOUT' });
  assert.equal(cancelled, 1);
  timeoutClient.close();
  const { client: connection } = await client({ fetch: async () => stalled() });
  const transport = connection.createBackendTransport();
  const controller = new AbortController();
  const reading = connection.readiness(controller.signal);
  await new Promise((resolve) => setImmediate(resolve));
  controller.abort();
  await assert.rejects(reading, { code: 'LIFECYCLE_CANCELLED' });
  assert.equal(getEventListeners(controller.signal, 'abort').length, 0);
  connection.close();
  await assert.rejects(connection.readiness(), { code: 'LIFECYCLE_CLOSED' });
  await assert.rejects(transport.request({ operation: 'getHealth' }), { code: 'BACKEND_DISCONNECTED' });
});

test('root exit revokes new requests but permits bounded in-flight safe evidence to finish', async () => {
  let finish;
  const { client: connection } = await client({ fetch: async () => new Response(new ReadableStream({
    start(controller) { finish = () => { controller.enqueue(Buffer.from(JSON.stringify(stopping(true)))); controller.close(); }; },
  }), { headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } }) });
  const transport = connection.createBackendTransport();
  const request = connection.requestShutdown('shutdown_one');
  await new Promise((resolve) => setImmediate(resolve));
  connection.retire();
  await assert.rejects(connection.readiness(), { code: 'LIFECYCLE_CLOSED' });
  await assert.rejects(transport.request({ operation: 'getHealth' }), { code: 'BACKEND_DISCONNECTED' });
  finish();
  assert.equal((await request).safe_to_exit, true);
  connection.close();

  let cancelled = 0;
  const { client: stalled } = await client({ requestTimeoutMs: 5, fetch: async () => new Response(new ReadableStream({
    cancel() { cancelled += 1; },
  }), { headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } }) });
  const pending = stalled.requestShutdown('shutdown_one');
  stalled.retire();
  await assert.rejects(pending, { code: 'LIFECYCLE_TIMEOUT' });
  assert.equal(cancelled, 1);
  stalled.close();
});

test('native loopback HTTP carries only main-held authentication and actual safe-exit facts', async (t) => {
  let requestDocument;
  let stopped = false;
  const requests = [];
  const server = createServer((request, response) => {
    requests.push({ method: request.method, url: request.url });
    assert.equal(request.headers.authorization, `Bearer ${requestDocument.token}`);
    const chunks = [];
    request.on('data', (chunk) => chunks.push(chunk));
    request.on('end', () => {
      response.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store' });
      if (request.method === 'POST') {
        assert.equal(JSON.parse(Buffer.concat(chunks).toString()).request_id, 'shutdown_one');
        response.end(JSON.stringify(stopping()));
        stopped = true;
      } else response.end(JSON.stringify(request.url.endsWith('/readiness') ? ready() : stopping(stopped)));
    });
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const { client: connection } = await client({}, (request) => {
    requestDocument = request;
    return listening(request, { port: server.address().port });
  });
  t.after(async () => { connection.close(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); });
  assert.equal((await connection.readiness()).phase, 'ready');
  assert.equal((await connection.requestShutdown('shutdown_one')).safe_to_exit, false);
  assert.equal((await connection.shutdownStatus()).safe_to_exit, true);
  assert.deepEqual(requests, [
    { method: 'GET', url: '/desktop/v1/readiness' }, { method: 'POST', url: '/desktop/v1/shutdown' },
    { method: 'GET', url: '/desktop/v1/shutdown' },
  ]);
});
