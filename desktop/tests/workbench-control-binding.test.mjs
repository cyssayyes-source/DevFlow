import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createHash, createHmac } from 'node:crypto';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { mkdtemp, mkdir, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { PassThrough, Writable } from 'node:stream';
import { ApplicationBackend } from '../dist/electron/main/backend/applicationBackend.js';
import { OwnedBackend } from '../dist/electron/main/backend/ownedBackend.js';
import { StartupHandshake } from '../dist/electron/main/backend/lifecycleHandshake.js';
import { OwnerHandshakeCodec } from '../dist/electron/main/backend/ownerHandshakeCodec.js';
import { canonicalLifecycleJson } from '../dist/electron/main/backend/lifecycleCodec.js';
import { RunControlIpc } from '../dist/electron/main/backend/controlIpc.js';
import { ApprovalReviewIpc } from '../dist/electron/main/backend/approvalReviewIpc.js';
import { RunActionsModel } from '../src/renderer/features/workbench/runActionsModel.ts';
import { codec, referenceApprovalState } from './human-interaction-fixtures.mjs';

async function setup(t, enabled = true) {
  const directory = await mkdtemp(path.join(tmpdir(), 'devflow-control-binding-'));
  const installation = path.join(directory, 'installation');
  const executable = Buffer.from('launcher boundary fixture');
  await mkdir(path.join(installation, 'python'), { recursive: true });
  await writeFile(path.join(installation, 'python/python.exe'), executable);
  await writeFile(path.join(installation, 'build.json'), JSON.stringify({ owner: 'devflow-desktop-runtime', format: 1,
    platform: process.platform, python_sha256: createHash('sha256').update(executable).digest('hex') }));
  const state = referenceApprovalState();
  const approval = state.snapshot.approval;
  const document = { format: 'devflow.approval-display.v1', arguments_hash: approval.review.arguments_hash,
    redaction_policy_version: approval.review.redaction_policy_version, complete: true,
    containers: [{ path: '', type: 'object', size: 1 }], fields: [{ path: '/patch', value: { type: 'text', value: 'Approved patch fixture' } }] };
  const text = JSON.stringify(document);
  const reference = approval.review.arguments_display.content_ref;
  Object.assign(reference, { size_bytes: Buffer.byteLength(text), sha256: createHash('sha256').update(text).digest('hex') });
  codec.validateResponse('getRun', 200, state.snapshot);
  const context = { state, calls: [], readiness: { protocol_version: 1, instance_id: 'instance_original', phase: 'ready',
    health: 'healthy', health_revision: 1, compatible: true, admission_open: true, reason_code: null },
    refreshes: 0, failReadiness: false, dropResponse: false, rootExit: null, childListener: undefined, startup: undefined };
  const server = createServer(async (incoming, response) => {
    const chunks = [];
    for await (const chunk of incoming) chunks.push(chunk);
    const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString()) : null;
    context.calls.push({ method: incoming.method, url: incoming.url, body, key: incoming.headers['idempotency-key'] });
    assert.equal(incoming.headers.authorization, `Bearer ${context.startup.token}`);
    response.setHeader('Content-Type', 'application/json');
    response.setHeader('Cache-Control', 'no-store');
    if (incoming.url === '/desktop/v1/readiness') {
      if (context.failReadiness) { response.statusCode = 503; response.end('{}'); return; }
      response.end(JSON.stringify(context.readiness)); return;
    }
    if (incoming.method === 'GET') {
      const url = new URL(incoming.url, 'http://127.0.0.1');
      const offset = Number(url.searchParams.get('offset')), limit = Number(url.searchParams.get('limit'));
      const points = [...text], part = points.slice(offset, offset + limit).join(''), end = offset + [...part].length;
      response.end(JSON.stringify({ ...reference, protocol_version: 1, run_id: approval.run_id, offset,
        next_offset: end < points.length ? end : null, total_code_points: points.length, text: part,
        truncated: end < points.length, projection_rule_version: 1 })); return;
    }
    if (context.dropResponse) { response.destroy(); return; }
    const run = { ...state.snapshot.run, version: state.snapshot.run.version + 1, last_event_seq: state.snapshot.run.last_event_seq + 1 };
    let receipt;
    if (incoming.url.endsWith('/retry')) {
      Object.assign(run, { id: 'run_unconfirmed_retry', status: 'queued', version: 1, last_event_seq: 0,
        retry_of_run_id: state.snapshot.run.id, pause_status: 'active', pause_generation: 0,
        blocking_approval_id: null, blocking_question_id: null, finished_at: null, result_message_id: null,
        cancel_requested_at: null });
      codec.validateResponse('retryRun', 201, run);
      response.statusCode = 201; response.end(JSON.stringify(run)); return;
    } else if (incoming.url.endsWith('/cancel')) {
      Object.assign(run, { status: 'cancelling', cancel_requested_at: '2026-12-07T00:00:00Z' });
      receipt = run;
      codec.validateResponse('cancelRun', 202, receipt);
    } else if (incoming.url.endsWith('/decision')) {
      Object.assign(run, { status: 'running' });
      receipt = { run, resume_intent_id: 'intent_original', approval: { ...approval, status: body.decision === 'approve' ? 'approved' : 'denied',
        decision: body.decision, version: approval.version + 1, decided_at: '2026-12-07T00:00:00Z' } };
      codec.validateResponse('decideApproval', 202, receipt);
    } else {
      Object.assign(run, { pause_status: 'requested', pause_generation: run.pause_generation + 1 });
      receipt = { run, blocking_reasons: ['manual_pause'] };
      codec.validateResponse('pauseRun', 202, receipt);
    }
    response.statusCode = 202; response.end(JSON.stringify(receipt));
  });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  const capabilities = ['desktop.lifecycle', 'projection.read', 'desktop.owner_watch', 'run.observe', ...(enabled ? ['run.control'] : [])];
  const versions = { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 };
  const wireCodec = new OwnerHandshakeCodec();
  const output = new PassThrough(), chunks = [];
  const input = new Writable({ write(chunk, _encoding, callback) { chunks.push(Buffer.from(chunk)); callback(); }, final(callback) {
    const frame = Buffer.concat(chunks);
    const request = context.startup = wireCodec.decode('StartupRequest', frame.subarray(4));
    const body = { protocol_version: 2, launch_id: request.launch_id, instance_id: 'instance_original', host: '127.0.0.1',
      port: server.address().port, phase: 'listening', versions, capabilities, compatible: true,
      owner_watch: { transport: 'inherited_pipe', descriptor: 3, verified: true } };
    body.proof = createHmac('sha256', Buffer.from(request.token, 'hex')).update('devflow-desktop-listening-v2\0').update(canonicalLifecycleJson(body)).digest('hex');
    const bytes = Buffer.from(JSON.stringify(body)), length = Buffer.alloc(4); length.writeUInt32BE(bytes.length);
    output.end(Buffer.concat([length, bytes])); callback();
  } });
  const client = await new StartupHandshake(Object.fromEntries(Object.entries(versions).map(([key, version]) => [key, [version]])),
    ['desktop.lifecycle', 'projection.read', 'desktop.owner_watch'], 2).exchange({ input, output, verifyChild: () => true });
  // Replace only process launch. HMAC negotiation, lifecycle HTTP, transport, codecs and IPC stay real.
  t.mock.method(OwnedBackend, 'launch', async () => ({ ok: true, backend: { connection: client,
    get state() { return { rootExit: context.rootExit }; }, subscribe(listener) { context.childListener = listener; return () => {}; } } }));
  const backend = new ApplicationBackend(installation, path.join(directory, 'data'));
  const handlers = new Map(), sender = {};
  const ipc = { handle: (channel, handler) => handlers.set(channel, handler), removeHandler: (channel) => handlers.delete(channel) };
  const control = new RunControlIpc(ipc, (event) => event === sender);
  const reviews = new ApprovalReviewIpc(ipc, (event) => event === sender, () => context.state);
  t.after(async () => {
    reviews.close(); await control.close(); client.close(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve));
    assert.equal(path.dirname(directory), path.resolve(tmpdir()));
    assert.ok(path.basename(directory).startsWith('devflow-control-binding-'));
    await rm(directory, { recursive: true, force: true });
  });
  await backend.start();
  assert.equal(backend.state.phase, 'ready', `${backend.state.code}: ${JSON.stringify(context.calls)}`);
  reviews.bind(backend);
  const transport = backend.controlTransport();
  if (transport) control.bind(transport, { state: () => context.state, available: () => backend.controlTransport() === transport,
    recoveryAvailable: () => backend.state.capabilities.includes('run.recover'),
    readiness: (signal) => backend.controlReadiness(signal), refresh: () => { context.refreshes += 1; },
    referenceApprovalVerified: (value) => reviews.verified(value) });
  return { context, backend, client, reviews, control, approval,
    invoke: (channel, request) => handlers.get(channel)(sender, request) };
}

test('a verified read-only handshake never binds commands or exposes command readiness', async (t) => {
  const { context, backend, invoke } = await setup(t, false);
  assert.ok(backend.observationTransport());
  assert.equal(backend.controlTransport(), undefined);
  await assert.rejects(backend.controlReadiness(new AbortController().signal), { code: 'CONTROL_UNAVAILABLE' });
  assert.deepEqual(await invoke('backend:cancel-run', { runId: context.state.selection.runId, idempotencyKey: 'cancel_unknown',
    body: { expected_run_version: context.state.snapshot.run.version } }), { outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' });
  assert.equal(context.calls.filter((call) => call.method === 'POST').length, 0);
});

test('run.control alone cannot authorize a retry that creates another Run', async (t) => {
  const { context, backend, invoke } = await setup(t);
  assert.ok(backend.controlTransport());
  Object.assign(context.state.snapshot.run, { status: 'failed', finished_at: '2026-12-07T00:00:00Z',
    result_message_id: 'message_formal_result', blocking_approval_id: null });
  context.state.snapshot.approval = null;
  context.state.snapshot.messages.next_cursor = 'fixture_result_not_loaded';
  context.state.connection = 'idle';
  codec.validateResponse('getRun', 200, context.state.snapshot);
  const before = context.calls.length;
  const command = { runId: context.state.selection.runId, idempotencyKey: 'retry_requires_new_confirmation',
    body: { expected_run_version: context.state.snapshot.run.version } };
  const result = await invoke('backend:retry-run', command);
  assert.equal(context.calls.length, before, 'a new Run must not be sent through ordinary control authority');
  assert.deepEqual(result, { outcome: 'not_sent', code: 'GENERATION_CONFIRMATION_REQUIRED' });
});

test('actual run.control handshake does not declare recovery or send recover POST', async (t) => {
  const { context, backend, invoke } = await setup(t);
  assert.ok(backend.state.capabilities.includes('run.control'));
  assert.ok(!backend.state.capabilities.includes('run.recover'));
  const result = await invoke('backend:recover-run', { runId: context.state.selection.runId,
    idempotencyKey: 'unsupported_recovery', body: { expected_run_version: context.state.snapshot.run.version, action: 'recheck' } });
  assert.deepEqual(result, { outcome: 'not_sent', code: 'RECOVERY_UNAVAILABLE' });
  assert.equal(context.calls.filter((call) => call.method === 'POST').length, 0);
});

test('real lifecycle/HTTP and main proof bind reference approval to the original backend and Run', async (t) => {
  const { context, backend, reviews, approval, invoke } = await setup(t);
  assert.equal(backend.controlTransport(), backend.observationTransport());
  const command = { runId: approval.run_id, targetId: approval.id, idempotencyKey: 'approved_original', body: {
    decision: 'approve', expected_run_version: context.state.snapshot.run.version,
    approval_revision: approval.approval_revision, expected_approval_version: approval.version } };
  assert.equal((await invoke('backend:decide-approval', command)).code, 'APPROVAL_REVIEW_REQUIRED');
  const request = { runId: approval.run_id, approvalId: approval.id, revision: approval.approval_revision,
    version: approval.version, bindingHash: approval.binding_hash };
  assert.equal((await invoke('backend:read-approval-review', request)).ok, true);
  assert.equal(reviews.verified(approval), true);
  assert.equal((await invoke('backend:decide-approval', command)).outcome, 'accepted');
  assert.equal(context.refreshes, 1);
  const posts = context.calls.filter((call) => call.method === 'POST');
  assert.equal(posts.length, 1);
  assert.equal(posts[0].url, `/api/v2/approvals/${approval.id}/decision`);
  assert.equal(posts[0].key, command.idempotencyKey);
  assert.deepEqual(posts[0].body, command.body);
  reviews.resetRenderer();
  assert.equal((await invoke('backend:decide-approval', { ...command, idempotencyKey: 'new_approval' })).code, 'APPROVAL_REVIEW_REQUIRED');
  context.readiness.instance_id = 'foreign_instance';
  assert.equal((await invoke('backend:pause-run', { runId: approval.run_id, idempotencyKey: 'foreign_readiness',
    body: { expected_pause_generation: context.state.snapshot.run.pause_generation } })).code, 'BACKEND_NOT_READY');
  assert.equal(context.calls.filter((call) => call.method === 'POST').length, 1);
});

test('reconciling cancellation bypasses failed readiness and root exit revokes the original command transport', async (t) => {
  const { context, backend, invoke } = await setup(t);
  Object.assign(context.readiness, { phase: 'reconciling', health: 'storage_fault', health_revision: 2,
    admission_open: false, reason_code: 'STORAGE_UNAVAILABLE' });
  await backend.status();
  assert.equal(backend.state.phase, 'reconciling');
  assert.equal(backend.observationTransport(), undefined);
  assert.ok(backend.controlTransport());
  context.state = { ...context.state, stale: true, connection: 'blocked' };
  context.failReadiness = true;
  const reads = context.calls.length;
  const command = { runId: context.state.selection.runId, idempotencyKey: 'cancel_original',
    body: { expected_run_version: context.state.snapshot.run.version } };
  context.dropResponse = true;
  assert.equal((await invoke('backend:cancel-run', command)).outcome, 'unknown');
  context.dropResponse = false;
  assert.equal((await invoke('backend:cancel-run', command)).outcome, 'accepted');
  assert.deepEqual(context.calls.slice(reads).map((call) => call.method), ['POST', 'POST']);
  assert.deepEqual(context.calls[reads], context.calls[reads + 1]);
  context.rootExit = { observation: 'exit', code: 1, signal: null };
  context.childListener({ rootExit: context.rootExit });
  assert.equal(backend.controlTransport(), undefined);
  assert.equal((await invoke('backend:cancel-run', { ...command, idempotencyKey: 'after_exit' })).code, 'BACKEND_UNAVAILABLE');
  assert.equal(context.calls.length, reads + 2);
});

test('a new renderer model cannot replace a dropped original HTTP cancellation after IPC reset', async (t) => {
  const { context, control, invoke } = await setup(t);
  const bridge = { cancelRun: (request) => invoke('backend:cancel-run', request) };
  context.dropResponse = true;
  const first = new RunActionsModel(bridge, () => 'cancel_before_reload');
  await first.submit(context.state, 'cancel', true);
  assert.equal(first.view(context.state.selection.runId, 'cancel').result.outcome, 'unknown');
  control.resetRenderer();
  context.state = { ...context.state, selection: { ...context.state.selection } };
  const second = new RunActionsModel(bridge, () => 'cancel_after_reload');
  await second.submit(context.state, 'cancel', true);
  assert.equal(second.view(context.state.selection.runId, 'cancel').attempt.request.idempotencyKey, 'cancel_before_reload');
  assert.equal(context.calls.filter((call) => call.method === 'POST').length, 1);
  context.dropResponse = false;
  await second.retryUnknown(context.state, 'cancel', true);
  const posts = context.calls.filter((call) => call.method === 'POST');
  assert.equal(posts.length, 2);
  assert.deepEqual(posts[0], posts[1]);
  assert.equal(second.view(context.state.selection.runId, 'cancel').result.outcome, 'accepted');
});
