import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { PassThrough, Writable } from 'node:stream';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { test } from 'node:test';
import { OwnerHandshakeCodec } from '../dist/electron/main/backend/ownerHandshakeCodec.js';
import { DesktopLifecycleCodec, canonicalLifecycleJson } from '../dist/electron/main/backend/lifecycleCodec.js';
import { StartupHandshake } from '../dist/electron/main/backend/lifecycleHandshake.js';

const root = fileURLToPath(new URL('../../', import.meta.url));
const versions = { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 };
const supported = Object.fromEntries(Object.entries(versions).map(([key, value]) => [key, [value]]));
const capabilities = ['desktop.lifecycle', 'projection.read', 'desktop.owner_watch'];
const codec = new OwnerHandshakeCodec();
const startup = { protocol_version: 2, launch_id: 'launch_one', token: 'ab'.repeat(32), supported_versions: supported,
  required_capabilities: capabilities, owner_watch: { transport: 'inherited_pipe', descriptor: 3 } };
function reply(request, changes = {}, domain = 2) {
  const body = { protocol_version: 2, launch_id: request.launch_id, instance_id: 'instance_one', host: '127.0.0.1',
    port: 12345, phase: 'listening', versions, capabilities, compatible: true,
    owner_watch: { transport: 'inherited_pipe', descriptor: 3, verified: true }, ...changes };
  body.proof = createHmac('sha256', Buffer.from(request.token, 'hex')).update(`devflow-desktop-listening-v${domain}\0`)
    .update(canonicalLifecycleJson(body)).digest('hex');
  return body;
}
function pipes(respond = reply, end = true) {
  const output = new PassThrough();
  let request;
  const chunks = [];
  const input = new Writable({ write(chunk, _encoding, callback) { chunks.push(Buffer.from(chunk)); callback(); },
    final(callback) {
      const frame = Buffer.concat(chunks);
      request = codec.decode('StartupRequest', frame.subarray(4));
      assert.equal(frame.readUInt32BE(0), frame.length - 4);
      const body = Buffer.from(JSON.stringify(respond(request)));
      const length = Buffer.alloc(4); length.writeUInt32BE(body.length);
      output.write(Buffer.concat([length, body]));
      if (end) output.end();
      callback();
    } });
  return { input, output, verifyChild: () => true, get request() { return request; } };
}

test('v2 generator tracks authoritative schema plus both Python semantic codecs', () => {
  execFileSync(process.execPath, ['scripts/generate-lifecycle-contracts.mjs', '--owner-watch', '--check'], {
    cwd: path.join(root, 'desktop'), encoding: 'utf8' });
});

test('owner-watch codec matches Python for versions, owner evidence and strict wire integers', () => {
  const listening = reply(startup);
  const cases = [{ kind: 'StartupRequest', body: startup }, { kind: 'Listening', body: listening },
    ...[{ protocol_version: 1 }, { owner_watch: undefined }, { owner_watch: { transport: 'inherited_pipe', descriptor: 4 } },
      { required_capabilities: ['desktop.lifecycle'] }].map((changes) => ({ kind: 'StartupRequest', body: { ...startup, ...changes } })),
    ...[{ owner_watch: { transport: 'inherited_pipe', descriptor: 3, verified: false } },
      { owner_watch: { transport: 'inherited_pipe', descriptor: 3, verified: 1 } }, { capabilities: ['desktop.lifecycle'] },
      { protocol_version: 1 }, { owner_watch: { transport: 'pid', descriptor: 3, verified: true } }]
      .map((changes) => ({ kind: 'Listening', body: { ...listening, ...changes } }))]
    .map(({ kind, body }, index) => ({ kind, document: JSON.stringify(body), accepted: index < 2 }));
  for (const original of ['"descriptor":3', '"protocol_version":2', '"api":[2']) {
    for (const suffix of ['.0', 'e0']) cases.push({ kind: 'StartupRequest', document: JSON.stringify(startup).replace(original, original + suffix), accepted: false });
  }
  const script = 'import json,sys\nfrom contracts.desktop_v2 import desktop_from_json\nfrom contracts.validation import ContractError\nresult=[]\nfor entry in json.load(sys.stdin):\n try:\n  desktop_from_json(entry["kind"],entry["document"].encode());result.append(True)\n except ContractError:result.append(False)\njson.dump(result,sys.stdout)';
  const expected = JSON.parse(execFileSync(path.join(root, '.venv/Scripts/python.exe'), ['-c', script], {
    cwd: root, encoding: 'utf8', input: JSON.stringify(cases), env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1' },
  }));
  cases.forEach((entry, index) => {
    assert.equal(expected[index], entry.accepted);
    let accepted = true;
    try { codec.decode(entry.kind, Buffer.from(entry.document)); } catch { accepted = false; }
    assert.equal(accepted, expected[index]);
  });
  assert.throws(() => new DesktopLifecycleCodec().validate('Listening', listening));
  assert.throws(() => codec.decode('Listening', Buffer.alloc(16385)), { code: 'HANDSHAKE_TOO_LARGE' });
});

test('v2 signed owner evidence survives into client while HTTP stays desktop-v1', async () => {
  const channels = pipes();
  const urls = [];
  const client = await new StartupHandshake(supported, capabilities, 2).exchange(channels, { fetch: async (url) => {
    urls.push(url);
    return new Response(JSON.stringify({ protocol_version: 1, instance_id: 'instance_one', phase: 'ready', health: 'healthy',
      health_revision: 1, compatible: true, admission_open: true, reason_code: null }), {
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } });
  } });
  assert.equal(channels.request.protocol_version, 2);
  assert.deepEqual(channels.request.owner_watch, { transport: 'inherited_pipe', descriptor: 3 });
  assert.equal(client.listening.protocol_version, 2);
  assert.equal(client.listening.owner_watch.verified, true);
  assert.equal((await client.readiness()).protocol_version, 1);
  assert.equal(urls[0], 'http://127.0.0.1:12345/desktop/v1/readiness');
  client.close();
});

test('wrong HMAC domain, swapped owner evidence and v1 response cannot downgrade v2', async () => {
  for (const respond of [(request) => reply(request, {}, 1), (request) => ({ ...reply(request), owner_watch: { transport: 'inherited_pipe', descriptor: 4, verified: true } }),
    (request) => reply(request, { protocol_version: 1 }), (request) => ({ ...reply(request), instance_id: 'other' })]) {
    await assert.rejects(new StartupHandshake(supported, capabilities, 2).exchange(pipes(respond)),
      (error) => ['LIFECYCLE_INVALID_DOCUMENT', 'HANDSHAKE_BINDING_MISMATCH'].includes(error.code));
  }
  assert.throws(() => new StartupHandshake(supported, ['desktop.lifecycle'], 2), { code: 'LIFECYCLE_INVALID_DOCUMENT' });
});

test('v2 still requires handshake EOF and verified original child after receiving signed frame', async () => {
  const channels = pipes(reply, false);
  await assert.rejects(new StartupHandshake(supported, capabilities, 2).exchange(channels, { handshakeTimeoutMs: 20 }), { code: 'HANDSHAKE_TIMEOUT' });
  let checks = 0;
  const replaced = pipes();
  replaced.verifyChild = () => ++checks === 1;
  await assert.rejects(new StartupHandshake(supported, capabilities, 2).exchange(replaced), { code: 'HANDSHAKE_PEER_UNVERIFIED' });
});
