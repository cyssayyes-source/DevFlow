import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { createServer } from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';
import { BackendHttpTransport } from '../dist/electron/main/backend/httpTransport.js';
import { RunStore } from '../dist/electron/main/backend/runStore.js';
import { ProjectionContentModel } from '../src/renderer/features/workbench/projectionContentModel.ts';

const root = fileURLToPath(new URL('../../', import.meta.url));
const codec = new FrozenV2BackendContractCodec();
const options = { retryDelayMs: 1, maxRetryDelayMs: 4, maxFailures: 3, refreshDelayMs: 1 };
let facts;
before(() => {
  facts = JSON.parse(execFileSync(path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python'),
    [path.join(root, 'desktop/tests/run-finalization-producer.py')], { cwd: root, encoding: 'utf8', timeout: 180_000,
      env: { ...process.env, PYTHONPATH: `${path.join(root, 'backend/src')}${path.delimiter}${root}`, PYTHONUTF8: '1' }, maxBuffer: 16 * 1024 * 1024 }));
});
const selection = (value) => ({ runId: value.run.id, sessionId: value.run.session_id, workspaceId: value.run.workspace_id });
async function until(predicate) {
  const deadline = Date.now() + 5000;
  while (!predicate()) {
    assert.ok(Date.now() < deadline, 'finalization consumer timed out');
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
}

test('actual candidate/rollback/terminal snapshots preserve authoritative result and validation semantics', () => {
  for (const value of [facts.before, facts.rolled_back, facts.after, facts.reopened]) codec.validateResponse('getRun', 200, value);
  assert.equal(facts.evidence.graph_position, 'completion_candidate');
  assert.equal(facts.before.run.status, 'running');
  assert.equal(Object.hasOwn(facts.before.run, 'result_message_id'), false);
  assert.deepEqual(facts.rolled_back, facts.before);
  assert.deepEqual(facts.reopened, facts.after);
  assert.equal(facts.after.run.status, 'succeeded');
  assert.equal(facts.after.run.validation_status, 'not_run');
  const result = facts.after.messages.items.find((message) => message.id === facts.after.run.result_message_id);
  assert.ok(result);
  assert.equal(result.usage_class, 'run_result');
  assert.equal(result.status, 'final');
  assert.equal(result.role, 'assistant');
  assert.equal(result.run_id, facts.before.run.id);
  assert.equal(Object.hasOwn(result, 'content'), false);
  assert.equal(facts.evidence.before_claims, 1);
  assert.equal(facts.evidence.after_claims, 0);
  assert.deepEqual(facts.evidence.counts_after_replay, facts.evidence.counts_before_replay);
  assert.equal(facts.evidence.sdk_http_requests, 4);
});

test('actual persisted terminal events trigger an authenticated HTTP/SSE snapshot refresh without guessing success', async (t) => {
  const requests = [];
  const token = 't'.repeat(64);
  let current = facts.before, stream;
  const server = createServer((request, response) => {
    requests.push({ method: request.method, url: request.url, authorization: request.headers.authorization });
    if (request.headers.authorization !== `Bearer ${token}`) { response.writeHead(401); response.end(); return; }
    const url = new URL(request.url, 'http://127.0.0.1');
    if (url.pathname === `/api/v2/runs/${facts.before.run.id}/events`) {
      assert.equal(url.searchParams.get('after_seq'), String(facts.before.run.last_event_seq));
      response.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-store' });
      response.flushHeaders(); stream = response;
    } else if (url.pathname === `/api/v2/runs/${facts.before.run.id}`) {
      response.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store' });
      response.end(JSON.stringify(current));
    } else { response.writeHead(404); response.end(); }
  });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  const transport = new BackendHttpTransport({ host: '127.0.0.1', port: server.address().port, token }, codec);
  const store = new RunStore(selection(facts.before), transport, options);
  t.after(async () => { await store.close(); transport.disconnect(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); });
  const seen = []; store.subscribe((state) => seen.push(state));
  await until(() => stream && store.state.connection === 'streaming');
  assert.equal(store.state.snapshot.run.status, 'running');
  assert.equal(Object.hasOwn(store.state.snapshot.run, 'result_message_id'), false);
  for (let index = 0; index < facts.events.length; index += 1) {
    const event = facts.events[index];
    codec.validateEvent({ id: `${event.run_id}:${event.seq}`, event: event.type, data: JSON.stringify(event) }, event);
  }
  // Serve the transaction's authoritative snapshot before notifying its durable
  // events. The store must load it rather than derive a terminal state from SSE.
  current = facts.after;
  stream.write(facts.frames.join(''));
  await until(() => store.state.connection === 'idle' && store.state.snapshot?.run.status === 'succeeded');
  assert.deepEqual(store.state.snapshot, facts.after);
  assert.equal(store.state.stale, false);
  assert.equal(requests.filter((request) => request.url.includes('/events')).length, 1);
  assert.ok(requests.every((request) => request.method === 'GET'));
  assert.ok(seen.filter((state) => state.snapshot?.run.status === 'succeeded').every((state) => state.snapshot.run.result_message_id === facts.receipt.result_message_id));
  await store.close();
  const reloaded = new RunStore(selection(facts.reopened), transport, options);
  t.after(() => reloaded.close()); reloaded.subscribe(() => {});
  await until(() => reloaded.state.snapshot?.run.status === 'succeeded');
  assert.equal(reloaded.state.connection, 'idle');
  assert.equal(reloaded.state.snapshot.messages.items.filter((message) => message.id === facts.receipt.result_message_id).length, 1);
  assert.equal(requests.filter((request) => request.url.includes('/events')).length, 1);
});

test('formal result body consumes the registered redacted projection and preserves the original digest', async () => {
  const message = facts.after.messages.items.find((value) => value.id === facts.receipt.result_message_id);
  const requests = [];
  const model = new ProjectionContentModel({ readProjection: async (request) => {
    requests.push(request);
    assert.equal(request.run_id, message.run_id); assert.equal(request.artifact_id, message.content_ref);
    assert.equal(request.sha256, message.content_hash);
    return { ok: true, page: facts.pages.find((page) => page.offset === request.offset) };
  } }, message.run_id, { artifact_id: message.content_ref, sha256: message.content_hash,
    classification: 'redacted_projection', total_code_points: message.content_offset });
  const chunks = [];
  await model.load();
  while (true) {
    assert.equal(model.snapshot().phase, 'ready');
    const page = model.snapshot().page; chunks.push(page.text);
    if (page.next_offset === null) break;
    await model.load(page.next_offset);
  }
  const text = chunks.join('');
  assert.equal(text, '[redacted] complete');
  assert.equal(text.includes('Explanation'), false);
  assert.equal(createHash('sha256').update(text).digest('hex'), message.content_hash);
  assert.equal([...text].length, message.content_offset);
  assert.deepEqual(facts.refused, ['raw_report', 'foreign_run', 'wrong_hash']);
  assert.equal(requests.length, facts.pages.length);
  model.cancel();
});
