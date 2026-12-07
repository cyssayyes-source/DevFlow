import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { EventEmitter } from 'node:events';
import { runInNewContext } from 'node:vm';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { RunObservationBroker } from '../dist/electron/main/backend/observationBroker.js';

const root = fileURLToPath(new URL('../../', import.meta.url));
const candidate = path.join(root, '.venv-contracts', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const fixtures = JSON.parse(execFileSync(process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python'),
  [path.join(root, 'desktop/tests/backend-codec-reference.py'), '--fixtures'], {
    cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1' }, maxBuffer: 16 * 1024 * 1024,
  }));
const base = fixtures.http.getRun.response;
const selection = { runId: base.run.id, sessionId: base.run.session_id, workspaceId: base.run.workspace_id };
const request = (id = 'observer_1', fields = {}) => ({ subscriptionId: id, selection, ...fields });
async function until(predicate) {
  const end = Date.now() + 1500;
  while (!predicate()) {
    assert.ok(Date.now() < end, 'condition timed out');
    await new Promise((resolve) => setTimeout(resolve, 1));
  }
}
function fakeTransport() {
  return {
    requests: [], streams: [],
    async request(input, options) { this.requests.push({ input, options }); return { status: 200, body: structuredClone(base) }; },
    streamEvents(input, callback, options) {
      this.streams.push({ input, callback, options });
      options.onOpen?.();
      return new Promise((resolve) => {
        options.signal.addEventListener('abort', resolve, { once: true });
        if (options.signal.aborted) resolve();
      });
    },
  };
}
function broker(t, options = {}) {
  const owner = new RunObservationBroker(options);
  const transport = fakeTransport();
  owner.bind(transport);
  t.after(() => owner.close());
  return { owner, transport };
}

test('no startup binding yields explicit unavailable, without creating an observation', async () => {
  const owner = new RunObservationBroker();
  assert.deepEqual(owner.observe(request(), () => assert.fail()), { ok: false, code: 'BACKEND_UNAVAILABLE' });
  await owner.close();
  assert.throws(() => owner.bind(fakeTransport()), /OBSERVATION_BINDING_EXISTS/);
});

test('only fixed observation fields cross the boundary; URL/header/path injection is rejected', (t) => {
  const { owner, transport } = broker(t);
  for (const input of [null, [], {}, request('../escape'), request('id', { token: 'secret' }),
    request('id', { url: 'https://example.com' }), request('id', { selection: { ...selection, root: 'C:/private' } }),
    request('id', { selection: { ...selection, runId: '../other' } })]) {
    assert.deepEqual(owner.observe(input, () => assert.fail()), { ok: false, code: 'INVALID_OBSERVATION' });
  }
  assert.equal(transport.requests.length, 0);
  assert.throws(() => owner.bind(fakeTransport()), /OBSERVATION_BINDING_EXISTS/);
});

test('updates coalesce behind one pending delivery and acknowledgements cannot skip it', async (t) => {
  const { owner, transport } = broker(t);
  const sent = [];
  assert.deepEqual(owner.observe(request(), (update) => sent.push(update)), { ok: true });
  await until(() => transport.streams.length === 1);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].state.connection, 'idle');
  owner.acknowledge({ subscriptionId: 'observer_1', delivery: sent[0].delivery + 1 });
  owner.acknowledge({ subscriptionId: 'foreign', delivery: sent[0].delivery });
  assert.equal(sent.length, 1);
  owner.acknowledge({ subscriptionId: 'observer_1', delivery: sent[0].delivery });
  assert.equal(sent.length, 2);
  assert.equal(sent[1].state.connection, 'streaming');
  assert.equal(sent[1].state.snapshot.run.id, selection.runId);
  owner.acknowledge({ subscriptionId: 'observer_1', delivery: sent[0].delivery });
  assert.equal(sent.length, 2);
});

test('different Run selection and duplicate IDs cannot replace an active observation', async (t) => {
  const { owner, transport } = broker(t);
  owner.observe(request(), () => {});
  assert.deepEqual(owner.observe(request(), () => {}), { ok: false, code: 'INVALID_OBSERVATION' });
  assert.deepEqual(owner.observe(request('second', { selection: { ...selection, runId: 'other' } }), () => {}),
    { ok: false, code: 'RUN_SELECTION_CONFLICT' });
  await until(() => transport.streams.length === 1);
  assert.equal(transport.requests.length, 1);
});

test('same-Run observers share one stream and releasing the last aborts it', async (t) => {
  const { owner, transport } = broker(t);
  owner.observe(request('first'), () => {});
  owner.observe(request('second'), () => {});
  await until(() => transport.streams.length === 1);
  owner.unobserve('first');
  assert.equal(transport.streams[0].options.signal.aborted, false);
  owner.unobserve('second');
  assert.equal(transport.streams[0].options.signal.aborted, true);
  assert.equal(transport.requests.length, 1);
});

test('main-only command source reads the shared immutable snapshot and refreshes its stream', async (t) => {
  const { owner, transport } = broker(t);
  assert.equal(owner.state, undefined);
  owner.refresh();
  owner.observe(request(), () => {});
  await until(() => transport.streams.length === 1);
  assert.deepEqual(owner.state.snapshot, base);
  assert.ok(Object.isFrozen(owner.state.snapshot));
  owner.refresh();
  await until(() => transport.streams.length === 2);
  assert.equal(transport.requests.length, 2);
  assert.equal(transport.streams[0].options.signal.aborted, true);
  owner.resetRenderer();
  assert.equal(owner.state, undefined);
});

test('navigation releases all state and late acknowledgements cannot acknowledge a new mount', async (t) => {
  const { owner, transport } = broker(t);
  const before = [];
  owner.observe(request(), (update) => before.push(update));
  await until(() => transport.streams.length === 1);
  owner.resetRenderer();
  const after = [];
  owner.observe(request(), (update) => after.push(update));
  await until(() => transport.streams.length === 2);
  assert.equal(transport.streams[0].options.signal.aborted, true);
  owner.acknowledge({ subscriptionId: 'observer_1', delivery: before[0].delivery });
  assert.equal(after.length, 1);
  owner.acknowledge({ subscriptionId: 'observer_1', delivery: after[0].delivery });
  assert.equal(after.length, 2);
});

test('unresponsive renderers receive one timeout and release their subscriptions', async (t) => {
  const { owner, transport } = broker(t, { ackTimeoutMs: 40 });
  const sent = [];
  owner.observe(request(), (update) => sent.push(update));
  await until(() => sent.at(-1)?.kind === 'error');
  assert.equal(sent.length, 2);
  assert.equal(sent[1].code, 'OBSERVATION_TIMEOUT');
  assert.equal(transport.streams[0].options.signal.aborted, true);
  assert.deepEqual(owner.observe(request(), () => {}), { ok: true });
});

test('observer counts are bounded and a send failure releases the failed observer', async (t) => {
  const { owner, transport } = broker(t);
  for (let index = 0; index < 8; index += 1) assert.deepEqual(owner.observe(request(`watch_${index}`), () => {}), { ok: true });
  assert.deepEqual(owner.observe(request('ninth'), () => {}), { ok: false, code: 'OBSERVATION_LIMIT' });
  owner.resetRenderer();
  owner.observe(request(), () => { throw new Error('window destroyed'); });
  assert.deepEqual(owner.observe(request(), () => {}), { ok: true });
  await until(() => transport.streams.length === 1);
});

function preload() {
  const ipc = new EventEmitter();
  ipc.sent = [];
  ipc.requests = [];
  ipc.send = (...args) => ipc.sent.push(args);
  ipc.reply = Promise.resolve({ ok: true });
  ipc.invoke = (...args) => { ipc.requests.push(args); return ipc.reply; };
  let bridge;
  const contextBridge = { exposeInMainWorld(name, api) { assert.equal(name, 'devflowDesktop'); bridge = api; } };
  runInNewContext(readFileSync(new URL('../dist/electron/preload/index.cjs', import.meta.url), 'utf8'), {
    exports: {}, require(name) { assert.equal(name, 'electron'); return { contextBridge, ipcRenderer: ipc }; },
    setTimeout, clearTimeout,
  });
  return { bridge, ipc };
}

test('sandbox preload exposes concrete methods, strips Electron event objects and acknowledges state', async () => {
  const { bridge, ipc } = preload();
  assert.deepEqual(Object.keys(bridge).sort(), ['answerQuestion', 'cancelProviderConnection', 'cancelRun', 'cancelWorkspaceDirectory', 'continueRun',
    'createSession', 'createWorkspace', 'decideApproval', 'getBackendStatus', 'listSessions', 'listWorkspaces', 'observeRun', 'retryRunObservation', 'pauseRun', 'prepareProviderConnection', 'readApprovalReview', 'readProjection', 'readRunPage', 'recoverRun', 'retryRun',
    'selectWorkspaceDirectory', 'submitGuidance', 'testProviderConnection', 'saveProviderCredential', 'removeProviderCredential',
    'getGenerationState', 'inspectGenerationProfile', 'selectGenerationWorkspace', 'registerGenerationProfile', 'revokeGenerationProfile',
    'resolveGenerationProfile', 'prepareGenerationRun', 'sendGenerationRun', 'confirmGenerationRun', 'resolveGenerationRun', 'revokeGenerationRun', 'invalidateGenerationSelection',
    'getOfflineModelState', 'selectOfflineModel', 'verifyOfflineModelSelection', 'cancelOfflineModelOperation',
    'downloadOfflineModel', 'forgetOfflineModelSelection'].sort());
  const updates = [];
  const stop = bridge.observeRun(selection, (update) => updates.push(update));
  const id = ipc.requests[0][1].subscriptionId;
  const privateEvent = { sender: 'privileged' };
  ipc.emit('backend:run-state', privateEvent, { kind: 'state', subscriptionId: id, delivery: 1, state: { snapshot: null } });
  assert.deepEqual(structuredClone(updates), [{ kind: 'state', state: { snapshot: null } }]);
  assert.deepEqual(structuredClone(ipc.sent[0]), ['backend:ack-run-state', { subscriptionId: id, delivery: 1 }]);
  stop(); stop();
  assert.equal(ipc.listenerCount('backend:run-state'), 0);
  await new Promise((resolve) => setImmediate(resolve));
});

test('observation retry preload fixes its channel and sanitizes IPC failure', async () => {
  const { bridge, ipc } = preload();
  ipc.reply = Promise.resolve({ ok: true });
  assert.deepEqual(await bridge.retryRunObservation(selection, 'ignored'), { ok: true });
  assert.deepEqual(structuredClone(ipc.requests), [['backend:retry-run-observation', selection]]);
  ipc.reply = Promise.reject(new Error('private authentication details'));
  assert.deepEqual(structuredClone(await bridge.retryRunObservation(selection)), { ok: false, code: 'BACKEND_UNAVAILABLE' });
});

test('preload reports unavailable and removes its listener instead of displaying fabricated state', async () => {
  const { bridge, ipc } = preload();
  ipc.reply = Promise.resolve({ ok: false, code: 'BACKEND_UNAVAILABLE' });
  const updates = [];
  bridge.observeRun(selection, (update) => updates.push(update));
  await until(() => updates.length === 1);
  assert.deepEqual(structuredClone(updates), [{ kind: 'error', code: 'BACKEND_UNAVAILABLE' }]);
  assert.equal(ipc.listenerCount('backend:run-state'), 0);
});

test('read-only status has no renderer parameters and redacts IPC failures', async () => {
  const { bridge, ipc } = preload();
  ipc.reply = Promise.reject(new Error('private details'));
  const result = await bridge.getBackendStatus({ token: 'forbidden' });
  assert.deepEqual(structuredClone(ipc.requests), [['backend:status']]);
  assert.equal(result.phase, 'unavailable');
  assert.equal(result.code, 'BACKEND_STATUS_UNAVAILABLE');
  assert.equal(result.backendExit, null);
  assert.ok(!JSON.stringify(result).includes('private'));
});

test('directory preload exposes fixed selection and cancellation without renderer path arguments', async () => {
  const { bridge, ipc } = preload();
  await bridge.selectWorkspaceDirectory({ path: 'forbidden' });
  await bridge.cancelWorkspaceDirectory({ path: 'forbidden' });
  assert.deepEqual(structuredClone(ipc.requests), [['workspace:select-directory'], ['workspace:cancel-directory']]);
  ipc.reply = Promise.reject(new Error('private filesystem details'));
  await assert.rejects(bridge.selectWorkspaceDirectory(), { message: 'DIRECTORY_SELECTION_FAILED' });
  ipc.reply = Promise.reject(new Error('private filesystem details'));
  await assert.rejects(bridge.cancelWorkspaceDirectory(), { message: 'DIRECTORY_SELECTION_FAILED' });
});

test('workbench preload fixes operation channels and keeps IPC write uncertainty', async () => {
  const { bridge, ipc } = preload();
  for (const [method, channel] of [['listWorkspaces', 'list-workspaces'], ['listSessions', 'list-sessions'],
    ['createWorkspace', 'create-workspace'], ['createSession', 'create-session']]) {
    ipc.reply = Promise.reject(new Error('private transport details'));
    const request = { requestId: 'one' };
    assert.deepEqual(structuredClone(await bridge[method](request)), method.startsWith('list')
      ? { ok: false, code: 'WORKBENCH_READ_FAILED' } : { outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' });
    assert.deepEqual(structuredClone(ipc.requests.at(-1)), [`workbench:${channel}`, request]);
  }
});

test('projection preload exposes one fixed method and sanitizes rejected IPC', async () => {
  const { bridge, ipc } = preload();
  ipc.reply = Promise.reject(new Error('private token'));
  const request = { run_id: 'one', artifact_id: 'two', sha256: 'a'.repeat(64), offset: 0, limit: 2 };
  assert.deepEqual(structuredClone(await bridge.readProjection(request)), { ok: false, code: 'PROJECTION_UNAVAILABLE' });
  assert.deepEqual(structuredClone(ipc.requests), [['backend:read-projection', request]]);
});

test('page preload exposes one fixed method and sanitizes rejected IPC', async () => {
  const { bridge, ipc } = preload();
  ipc.reply = Promise.reject(new Error('private cursor'));
  const request = { runId: 'run_one', version: 1, sequence: 0, collection: 'tools', direction: 'next', page: 0 };
  assert.deepEqual(structuredClone(await bridge.readRunPage(request)), { ok: false, code: 'RUN_PAGE_UNAVAILABLE' });
  assert.deepEqual(structuredClone(ipc.requests), [['backend:read-run-page', request]]);
});

test('approval preload exposes its fixed identity method and sanitizes rejected IPC', async () => {
  const { bridge, ipc } = preload();
  ipc.reply = Promise.reject(new Error('private approval content'));
  const request = { runId: 'run_one', approvalId: 'approval_one', revision: 1, version: 1, bindingHash: 'a'.repeat(64) };
  assert.deepEqual(structuredClone(await bridge.readApprovalReview(request)), { ok: false, code: 'APPROVAL_REVIEW_UNAVAILABLE' });
  assert.deepEqual(structuredClone(ipc.requests), [['backend:read-approval-review', request]]);
});

test('dispose before registration resolves cannot resurrect listeners and drops late state', async () => {
  const { bridge, ipc } = preload();
  let resolve;
  ipc.reply = new Promise((done) => { resolve = done; });
  const stop = bridge.observeRun(selection, () => assert.fail());
  const id = ipc.requests[0][1].subscriptionId;
  stop();
  resolve({ ok: true });
  await new Promise((done) => setImmediate(done));
  ipc.emit('backend:run-state', {}, { subscriptionId: id, delivery: 1, state: {} });
  assert.equal(ipc.listenerCount('backend:run-state'), 0);
  assert.ok(ipc.sent.every(([channel]) => channel === 'backend:unobserve-run'));
});

test('preload filters duplicate/foreign state and propagates observation timeout', async () => {
  const { bridge, ipc } = preload();
  const updates = [];
  bridge.observeRun(selection, (update) => updates.push(update));
  const id = ipc.requests[0][1].subscriptionId;
  const event = { kind: 'state', subscriptionId: id, delivery: 1, state: {} };
  ipc.emit('backend:run-state', {}, event);
  ipc.emit('backend:run-state', {}, event);
  ipc.emit('backend:run-state', {}, { ...event, subscriptionId: 'foreign', delivery: 2 });
  assert.equal(updates.length, 1);
  ipc.emit('backend:run-state', {}, { kind: 'error', subscriptionId: id, delivery: 2, code: 'OBSERVATION_TIMEOUT' });
  assert.equal(updates.length, 2);
  assert.equal(updates[1].code, 'OBSERVATION_TIMEOUT');
  assert.equal(ipc.listenerCount('backend:run-state'), 0);
  await new Promise((resolve) => setImmediate(resolve));
});

test('renderer callback failures detach observation and rejected IPC details stay private', async () => {
  const { bridge, ipc } = preload();
  const stop = bridge.observeRun(selection, () => { throw new Error('callback failed'); });
  ipc.emit('backend:run-state', {}, { kind: 'state', subscriptionId: ipc.requests[0][1].subscriptionId, delivery: 1, state: {} });
  assert.equal(ipc.listenerCount('backend:run-state'), 0);
  stop();
  ipc.reply = Promise.reject(new Error('private transport detail'));
  const updates = [];
  bridge.observeRun(selection, (update) => updates.push(update));
  await until(() => updates.length === 1);
  assert.deepEqual(structuredClone(updates), [{ kind: 'error', code: 'OBSERVATION_FAILED' }]);
});

test('each control preload method uses one fixed channel and does not expose invoke or binding', async () => {
  const { bridge, ipc } = preload();
  const channels = { pauseRun: 'backend:pause-run', continueRun: 'backend:continue-run', submitGuidance: 'backend:submit-guidance',
    answerQuestion: 'backend:answer-question', cancelRun: 'backend:cancel-run', decideApproval: 'backend:decide-approval',
    recoverRun: 'backend:recover-run', retryRun: 'backend:retry-run' };
  ipc.reply = Promise.resolve({ outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' });
  const input = { runId: 'run_one', idempotencyKey: 'one', body: {} };
  for (const [method, channel] of Object.entries(channels)) {
    assert.deepEqual(await bridge[method](input, 'https://foreign'), { outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' });
    assert.deepEqual(ipc.requests.at(-1), [channel, input]);
  }
  assert.equal(bridge.invoke, undefined);
  assert.equal(bridge.bind, undefined);
  ipc.reply = Promise.reject(new Error('private transport credential'));
  assert.deepEqual(structuredClone(await bridge.cancelRun(input)), { outcome: 'unknown', code: 'COMMAND_CHANNEL_UNAVAILABLE' });
});
