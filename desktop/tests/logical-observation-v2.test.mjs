import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { test } from 'node:test';
import { LogicalObservationCodec } from '../dist/electron/main/backend/logicalObservationCodec.js';
import { BackendHttpTransport } from '../dist/electron/main/backend/httpTransport.js';
import { DesktopLifecycleClient } from '../dist/electron/main/backend/lifecycleClient.js';
import { OwnerHandshakeCodec } from '../dist/electron/main/backend/ownerHandshakeCodec.js';
import { RunStore } from '../dist/electron/main/backend/runStore.js';
import { RunControlBroker } from '../dist/electron/main/backend/controlBroker.js';
import { fixtures, oracle, selection, accountingEvent, frame } from './logical-observation-fixtures.mjs';

const codec = new LogicalObservationCodec('logical-observation.v2');
const clone = structuredClone;
const bytes = (value) => Buffer.from(JSON.stringify(value));

test('v2 Python/desktop readers agree on exact catalog identity, native aliases, context and closed bounds', () => {
  const cases = [{ kind: 'snapshot', version: 2, document: JSON.stringify(fixtures.snapshotV2) }];
  for (const [name, version, reviewName, reviewVersion] of [
    ['native.edit_file', 3, 'edit_file', 3], ['mcp.local.write', 7, 'mcp.local.write', 7],
    ['native.apply_patch', 5, 'apply_patch', 1], ['native.execute_process', 4, 'execute_process', 1],
    ['native.write_file', 3, 'write_file', 1], ['mcp.local.write', 7, 'write', 7],
  ]) {
    const value = clone(fixtures.snapshotV2);
    Object.assign(value.tools[0], { tool_name: name, tool_version: version });
    Object.assign(value.approval.review, { tool_name: reviewName, tool_version: reviewVersion });
    cases.push({ kind: 'snapshot', version: 2, document: JSON.stringify(value) });
  }
  for (const mutate of [
    (value) => { value.approval.review.tool_name = 'edit_file'; },
    (value) => { value.approval.review.tool_version = 0; },
    (value) => { value.approval.review.tool_version = true; },
    (value) => { value.approval.review.extra = true; },
    (value) => { value.approval.run_id = 'foreign'; },
    (value) => { value.tools[0].context_revision = 99; },
    (value) => { value.run.context_revision = 1; value.approval.context_revision = 1; },
    (value) => { value.tools.push(clone(value.tools[0])); },
    (value) => { value.accounting.run_id = 'foreign'; },
  ]) {
    const value = clone(fixtures.snapshotV2); mutate(value);
    cases.push({ kind: 'snapshot', version: 2, document: JSON.stringify(value) });
  }
  cases.push({ kind: 'snapshot', version: 2, document: JSON.stringify(fixtures.snapshotV2).replace('"tool_version":3', '"tool_version":3.0') });
  cases.push({ kind: 'snapshot', version: 2, document: '{"approval":null,"approval":null}' });
  const expected = oracle('--cases', cases);
  for (const [index, item] of cases.entries()) {
    let accepted = true;
    try { codec.decodeSnapshot(Buffer.from(item.document)); } catch { accepted = false; }
    assert.equal(accepted, expected[index].accepted, `case ${index}`);
  }
  assert.ok(expected[0].accepted);
  assert.throws(() => new LogicalObservationCodec().decodeSnapshot(bytes(fixtures.snapshotV2)));
  assert.throws(() => codec.decodeSnapshot(bytes(fixtures.snapshot)));
});

test('v2 decision responses retain strict run facts and original v1 reader refusal', () => {
  codec.validateResponse('decideApproval', 202, fixtures.approvalV2);
  assert.throws(() => new LogicalObservationCodec().validateResponse('decideApproval', 202, fixtures.approvalV2));
  for (const key of ['run_id', 'context_revision']) {
    const value = clone(fixtures.approvalV2); value.approval[key] = key === 'run_id' ? 'foreign' : 999;
    assert.throws(() => codec.validateResponse('decideApproval', 202, value));
  }
  assert.throws(() => codec.decodeJson(JSON.stringify(fixtures.approvalV2).replace('"tool_version":3', '"tool_version":3e0')));
});

test('verified capability prefers v2 while original v1-only handshakes remain usable', () => {
  const binding = { host: '127.0.0.1', port: 45123, token: 'ab'.repeat(32) };
  for (const capabilities of [['logical-observation.v1'], ['logical-observation.v2'], ['logical-observation.v1', 'logical-observation.v2']]) {
    const listening = { protocol_version: 2, launch_id: 'launch_one', instance_id: 'desktop_instance',
      host: binding.host, port: binding.port, phase: 'listening', versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 },
      capabilities: ['desktop.owner_watch', ...capabilities], owner_watch: { transport: 'inherited_pipe', descriptor: 3, verified: true },
      compatible: true, proof: 'c'.repeat(64) };
    const client = new DesktopLifecycleClient(binding, listening, new OwnerHandshakeCodec());
    assert.equal(client.createLogicalObservationTransport().observationProtocol,
      capabilities.includes('logical-observation.v2') ? 'logical-observation.v2' : 'logical-observation.v1');
    client.close();
  }
});

test('named decision receipt cannot substitute the original exact tool or binding', async (t) => {
  for (const mutate of [
    (approval) => { approval.review.tool_version += 1; },
    (approval) => { approval.review.tool_name = 'edit_file'; },
    (approval) => { approval.binding_hash = 'f'.repeat(64); },
    (approval) => { approval.call_id = 'foreign'; },
  ]) {
    const value = clone(fixtures.snapshotV2), reply = clone(fixtures.approvalV2);
    reply.run = { ...clone(value.run), status: 'running' };
    reply.approval = { ...clone(value.approval), status: 'approved', decision: 'approve', decided_at: '2026-12-08T00:00:00Z' };
    mutate(reply.approval);
    const state = { selection: selection(value), snapshot: value, connection: 'streaming', stale: false, error: null };
    const broker = new RunControlBroker({ request: async () => ({ status: 202, body: reply }) },
      { state: () => state, readiness: async () => ({ compatible: true }), refresh: () => {} });
    t.after(() => broker.close());
    const command = { runId: value.run.id, targetId: value.approval.id, idempotencyKey: 'decision',
      body: { decision: 'approve', approval_revision: value.approval.approval_revision,
        expected_run_version: value.run.version, expected_approval_version: value.approval.version } };
    assert.equal((await broker.execute('decideApproval', command)).outcome, 'unknown');
  }
});

test('loopback v2 snapshot/SSE and original decision route pass store and command readers', async (t) => {
  const value = clone(fixtures.snapshotV2), seen = [];
  const event = accountingEvent(value, value.run.last_event_seq + 1);
  const response = clone(fixtures.approvalV2);
  response.run = { ...clone(value.run), status: 'running', last_event_seq: event.seq };
  response.approval = { ...clone(value.approval), status: 'approved', decision: 'approve',
    decided_at: '2026-12-08T00:00:00Z', version: value.approval.version + 1 };
  const server = createServer((request, reply) => {
    seen.push(request.url);
    assert.equal(request.headers.authorization, `Bearer ${'a'.repeat(64)}`);
    if (request.url.includes('/events?')) {
      reply.writeHead(200, { 'content-type': 'text/event-stream' });
      reply.write(`id: ${frame(event).id}\nevent: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`);
    } else {
      reply.writeHead(request.method === 'POST' ? 202 : 200, { 'content-type': 'application/json' });
      reply.end(JSON.stringify(request.method === 'POST' ? response : value));
    }
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const transport = new BackendHttpTransport({ host: '127.0.0.1', port: server.address().port, token: 'a'.repeat(64) },
    codec, { observationProtocol: 'logical-observation.v2' });
  const store = new RunStore(selection(value), transport, { retryDelayMs: 1, maxRetryDelayMs: 4, maxFailures: 2, refreshDelayMs: 1 });
  const broker = new RunControlBroker(transport, { state: () => store.state, readiness: async () => ({ compatible: true }), refresh: () => {} });
  t.after(async () => { await broker.close(); await store.close(); transport.disconnect(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); });
  store.subscribe(() => {});
  const deadline = Date.now() + 4000;
  while (store.state.snapshot?.run.last_event_seq !== event.seq) {
    assert.ok(Date.now() < deadline, 'v2 store did not consume SSE');
    await new Promise((resolve) => setTimeout(resolve, 1));
  }
  const command = { runId: value.run.id, targetId: value.approval.id, idempotencyKey: 'original_decision',
    body: { decision: 'approve', approval_revision: value.approval.approval_revision,
      expected_run_version: value.run.version, expected_approval_version: value.approval.version } };
  assert.equal((await broker.execute('decideApproval', command)).outcome, 'accepted');
  assert.deepEqual(seen, [`/logical-observation/v2/runs/${value.run.id}`,
    `/logical-observation/v2/runs/${value.run.id}/events?after_seq=${value.run.last_event_seq}`,
    `/api/v2/approvals/${value.approval.id}/decision`]);
});
