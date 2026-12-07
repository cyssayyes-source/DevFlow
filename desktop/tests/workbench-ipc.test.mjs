import assert from 'node:assert/strict';
import { mkdtemp, mkdir, realpath, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { createServer } from 'node:http';
import path from 'node:path';
import test from 'node:test';
import { WorkspaceDirectoryBroker } from '../dist/electron/main/workspaceDirectory.js';
import { WorkbenchIpc } from '../dist/electron/main/backend/workbenchIpc.js';
import { BackendHttpError, BackendHttpTransport } from '../dist/electron/main/backend/httpTransport.js';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';

const workspace = { id: 'workspace_one', name: 'Project', canonical_root: 'C:\\chosen', created_at: '2026-12-07T00:00:00Z' };
const session = { id: 'session_one', workspace_id: workspace.id, title: 'Task', created_at: workspace.created_at, archived_at: null, current_run: null };
const sessionRequest = { requestId: 'request_one', workspaceId: workspace.id, title: session.title };
const channel = (name) => `workbench:${name}`;
function fixture(t) {
  const handlers = new Map();
  const sender = {};
  const directory = new WorkspaceDirectoryBroker();
  const state = { valid: true, ready: true, calls: [], reads: [],
    respond: async (request) => ({ status: 201, body: request.operation === 'createWorkspace'
      ? { ...workspace, canonical_root: request.body.root, name: request.body.name } : { ...session, title: request.body.title } }),
    page: async () => ({ items: [], next_cursor: null }) };
  const connection = {
    request: async (request, options) => {
      state.calls.push({ request: structuredClone(request), signal: options.signal });
      return request.operation === 'listSessions' ? { status: 200, body: await state.page(options.signal) } : state.respond(request, options.signal);
    },
    listWorkspaces: async (query, options) => { state.reads.push(query); return state.page(options.signal); },
  };
  state.connection = connection;
  const owner = new WorkbenchIpc({ handle: (key, handler) => handlers.set(key, handler), removeHandler: (key) => handlers.delete(key) },
    (event) => event === sender && state.valid, directory, () => state.ready ? state.connection : undefined);
  t.after(() => owner.close());
  return { owner, handlers, state, directory, sender, invoke: (name, ...args) => handlers.get(channel(name))(sender, ...args) };
}
async function selection(t, broker) {
  const root = await mkdtemp(path.join(tmpdir(), 'devflow-workbench-ipc-'));
  t.after(async () => {
    assert.equal(path.dirname(root), path.resolve(tmpdir()));
    assert.ok(path.basename(root).startsWith('devflow-workbench-ipc-'));
    await rm(root, { recursive: true, force: true, maxRetries: 3 });
  });
  const chosen = path.join(root, 'chosen');
  await mkdir(chosen);
  return broker.select(async () => ({ canceled: false, filePaths: [chosen] }), () => true);
}
const tick = () => new Promise((resolve) => setImmediate(resolve));
const deferred = () => {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
};

test('four fixed channels reject foreign callers, paths and unavailable writes before selection', async (t) => {
  const { handlers, invoke, state } = fixture(t);
  assert.deepEqual([...handlers.keys()], ['list-workspaces', 'list-sessions', 'create-workspace', 'create-session'].map(channel));
  for (const name of ['list-workspaces', 'list-sessions', 'create-workspace', 'create-session']) {
    assert.equal((await handlers.get(channel(name))({}, {})).code, 'WORKBENCH_INVALID_REQUEST');
    assert.equal((await invoke(name, {}, {})).code, 'WORKBENCH_INVALID_REQUEST');
  }
  assert.equal((await invoke('create-workspace', { requestId: 'one', selectionId: 'selected', name: 'Project', root: 'C:\\forged' })).code, 'WORKBENCH_INVALID_REQUEST');
  state.ready = false;
  assert.equal((await invoke('create-session', sessionRequest)).outcome, 'not_sent');
  assert.equal(state.calls.length, 0);
});

test('a real selection supplies only the main-owned canonical root and is consumed once', async (t) => {
  const { directory, invoke, state } = fixture(t);
  const chosen = await selection(t, directory);
  const request = { requestId: 'one', selectionId: chosen.selectionId, name: 'Project' };
  const accepted = await invoke('create-workspace', request);
  assert.equal(accepted.outcome, 'accepted');
  assert.equal(state.calls[0].request.body.root, await realpath(chosen.path));
  assert.deepEqual(await invoke('create-workspace', request), accepted);
  assert.equal((await invoke('create-workspace', { ...request, requestId: 'two' })).outcome, 'not_sent');
  assert.equal(state.calls.length, 1);
});

test('duplicate in-flight creates share one POST and have bounded IPC waiters', async (t) => {
  const { invoke, state } = fixture(t);
  let reply;
  state.respond = () => new Promise((resolve) => { reply = resolve; });
  const first = invoke('create-session', sessionRequest);
  const duplicates = Array.from({ length: 7 }, () => invoke('create-session', sessionRequest));
  assert.equal((await invoke('create-session', sessionRequest)).code, 'WORKBENCH_BUSY');
  assert.equal(state.calls.length, 1);
  reply({ status: 201, body: session });
  assert.ok((await Promise.all([first, ...duplicates])).every((result) => result.outcome === 'accepted'));
  assert.equal((await invoke('create-session', { ...sessionRequest, title: 'changed' })).code, 'WORKBENCH_REQUEST_REUSED');
  assert.equal(state.calls.length, 1);
});

test('navigation during path verification prevents dispatch and revokes the pending result', async (t) => {
  const { directory, invoke, state, owner } = fixture(t);
  const chosen = await selection(t, directory);
  const pending = invoke('create-workspace', { requestId: 'one', selectionId: chosen.selectionId, name: 'Project' });
  owner.resetRenderer();
  directory.resetRenderer();
  assert.equal((await pending).outcome, 'not_sent');
  assert.equal(state.calls.length, 0);
});

test('a changed backend connection during path verification prevents dispatch', async (t) => {
  const { directory, invoke, state } = fixture(t);
  const chosen = await selection(t, directory);
  const pending = invoke('create-workspace', { requestId: 'one', selectionId: chosen.selectionId, name: 'Project' });
  state.connection = { ...state.connection };
  assert.equal((await pending).code, 'WORKBENCH_CANCELLED');
  assert.equal(state.calls.length, 0);
});

test('lost POST reply remains unknown across renderer resets and never automatically resends', async (t) => {
  const { invoke, state, owner } = fixture(t);
  state.respond = (_request, signal) => new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(new Error('private transport')), { once: true }));
  const pending = invoke('create-session', sessionRequest);
  await tick();
  owner.resetRenderer();
  const result = await pending;
  assert.deepEqual(result, { outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' });
  assert.deepEqual(await invoke('create-session', sessionRequest), result);
  assert.equal(state.calls.length, 1);
});

test('late create receipts stay in main when their renderer, capability or backend owner changes', async (t) => {
  for (const kind of ['session', 'workspace']) {
    for (const boundary of ['renderer', 'sender', 'capability', 'connection', 'close']) {
      await t.test(`${kind}: ${boundary}`, async (t) => {
        const { invoke, state, owner, directory } = fixture(t);
        const received = deferred(), response = deferred();
        state.respond = async (request) => { received.resolve(request); return response.promise; };
        const request = kind === 'session' ? sessionRequest : {
          requestId: 'workspace_request', selectionId: (await selection(t, directory)).selectionId, name: workspace.name,
        };
        const first = invoke(`create-${kind}`, request);
        const sent = await received.promise;
        const duplicate = invoke(`create-${kind}`, request);
        if (boundary === 'renderer') owner.resetRenderer();
        else if (boundary === 'sender') state.valid = false;
        else if (boundary === 'capability') state.ready = false;
        else if (boundary === 'connection') state.connection = { ...state.connection };
        else owner.close();
        response.resolve({ status: 201, body: kind === 'session' ? session : { ...workspace, canonical_root: sent.body.root } });
        for (const result of await Promise.all([first, duplicate])) {
          assert.deepEqual(result, { outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' });
        }
        assert.equal(state.calls.length, 1);
      });
    }
  }
});

test('each original-request waiter owns its delivery while main retains the real receipt', async (t) => {
  const { invoke, state, owner } = fixture(t);
  const response = deferred();
  state.respond = () => response.promise;
  const oldDocument = invoke('create-session', sessionRequest);
  owner.resetRenderer();
  const currentDocument = invoke('create-session', sessionRequest);
  response.resolve({ status: 201, body: session });
  assert.deepEqual(await oldDocument, { outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' });
  const accepted = { outcome: 'accepted', value: session };
  assert.deepEqual(await currentDocument, accepted);
  const original = state.connection;
  state.ready = false;
  assert.deepEqual(await invoke('create-session', sessionRequest), { outcome: 'not_sent', code: 'WORKBENCH_UNAVAILABLE' });
  state.ready = true;
  state.connection = { ...original };
  assert.deepEqual(await invoke('create-session', sessionRequest), { outcome: 'not_sent', code: 'WORKBENCH_UNAVAILABLE' });
  state.connection = original;
  assert.deepEqual(await invoke('create-session', sessionRequest), accepted);
  assert.equal(state.calls.length, 1);
});

test('actual HTTP receipts and pages cannot cross a later IPC owner change', { timeout: 10_000 }, async (t) => {
  const { invoke, state, owner } = fixture(t);
  const requests = [];
  const token = 'test-only-workbench-owner-0000000000000000';
  const server = createServer(async (request, response) => {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    requests.push({ method: request.method, url: request.url, authorization: request.headers.authorization,
      body: chunks.length ? JSON.parse(Buffer.concat(chunks).toString('utf8')) : null });
    response.writeHead(request.method === 'POST' ? 201 : 200, { 'Content-Type': 'application/json' });
    response.end(JSON.stringify(request.method === 'POST' ? session : { items: [workspace], next_cursor: null }));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const client = new BackendHttpTransport({ host: '127.0.0.1', port: server.address().port, token }, new FrozenV2BackendContractCodec());
  t.after(async () => {
    client.disconnect(); server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  });
  const received = deferred(), deliver = deferred();
  const pageReceived = deferred(), pageDeliver = deferred();
  const connection = state.connection = {
    request: async (...args) => {
      const response = await client.request(...args);
      received.resolve(); await deliver.promise;
      return response;
    },
    listWorkspaces: async (...args) => {
      const page = await client.listWorkspaces(...args);
      pageReceived.resolve(); await pageDeliver.promise;
      return page;
    },
  };
  // The barrier delays only delivery of an already decoded real HTTP response.
  const pending = invoke('create-session', sessionRequest);
  await received.promise;
  owner.resetRenderer();
  deliver.resolve();
  assert.deepEqual(await pending, { outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' });
  assert.deepEqual(await invoke('create-session', sessionRequest), { outcome: 'accepted', value: session });
  state.ready = false;
  assert.equal((await invoke('create-session', sessionRequest)).code, 'WORKBENCH_UNAVAILABLE');
  state.ready = true;
  const pendingPage = invoke('list-workspaces', { limit: 1 });
  await pageReceived.promise;
  state.connection = { ...connection };
  pageDeliver.resolve();
  assert.deepEqual(await pendingPage, { ok: false, code: 'WORKBENCH_CANCELLED' });
  assert.equal((await invoke('create-session', sessionRequest)).code, 'WORKBENCH_UNAVAILABLE');
  assert.deepEqual(requests, [
    { method: 'POST', url: '/api/v2/sessions', authorization: `Bearer ${token}`, body: { workspace_id: session.workspace_id, title: session.title } },
    { method: 'GET', url: '/workbench/v1/workspaces?limit=1', authorization: `Bearer ${token}`, body: null },
  ]);
});

test('a late metadata page requires its original read capability and connection', async (t) => {
  for (const kind of ['workspaces', 'sessions']) {
    for (const boundary of ['capability', 'connection']) {
      await t.test(`${kind}: ${boundary}`, async (t) => {
        const { invoke, state } = fixture(t);
        const response = deferred();
        state.page = () => response.promise;
        const pending = invoke(`list-${kind}`, {});
        if (boundary === 'capability') state.ready = false;
        else state.connection = { ...state.connection };
        response.resolve({ items: [kind === 'workspaces' ? workspace : session], next_cursor: null });
        assert.deepEqual(await pending, { ok: false, code: 'WORKBENCH_CANCELLED' });
      });
    }
  }
});

test('a same-title response with different workspace is uncertain and is never auto-adopted', async (t) => {
  const { invoke, state } = fixture(t);
  state.respond = async () => ({ status: 201, body: { ...session, workspace_id: 'other' } });
  assert.deepEqual(await invoke('create-session', sessionRequest), { outcome: 'unknown', code: 'WORKBENCH_RESPONSE_MISMATCH' });
});

test('a workspace response for a different canonical root cannot be adopted', async (t) => {
  const { invoke, state, directory } = fixture(t);
  const chosen = await selection(t, directory);
  state.respond = async () => ({ status: 201, body: { ...workspace, canonical_root: path.join(chosen.path, 'other') } });
  assert.deepEqual(await invoke('create-workspace', { requestId: 'one', selectionId: chosen.selectionId, name: workspace.name }),
    { outcome: 'unknown', code: 'WORKBENCH_RESPONSE_MISMATCH' });
});

test('invalid error documents cannot disclose details or falsely prove a POST rejection', async (t) => {
  const { invoke, state } = fixture(t);
  state.respond = async () => { throw new BackendHttpError(409, { private: 'path' }); };
  assert.deepEqual(await invoke('create-session', sessionRequest), { outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' });
  state.page = async () => { throw new BackendHttpError(422, { private: 'path' }); };
  assert.deepEqual(await invoke('list-workspaces', {}), { ok: false, code: 'WORKBENCH_READ_FAILED' });
});

test('validated conflicts are rejected while service errors retain an uncertain outcome', async (t) => {
  const { invoke, state } = fixture(t);
  const error = (code) => ({ request_id: 'backend_request', error: { code, message: 'Request failed', retryable: false, details: {} } });
  state.respond = async () => { throw new BackendHttpError(409, error('WORKSPACE_CONFLICT')); };
  assert.deepEqual(await invoke('create-session', sessionRequest), { outcome: 'rejected', code: 'WORKSPACE_CONFLICT' });
  state.respond = async () => { throw new BackendHttpError(503, error('SERVICE_UNAVAILABLE')); };
  assert.deepEqual(await invoke('create-session', { ...sessionRequest, requestId: 'another' }), { outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' });
});

test('list bounds, cancellation and closed owners cannot leak late pages', async (t) => {
  const { invoke, state, owner } = fixture(t);
  for (const query of [{ url: 'http://foreign' }, { limit: 0 }, { limit: 101 }, { cursor: '' }]) {
    assert.equal((await invoke('list-workspaces', query)).ok, false);
  }
  assert.equal(state.reads.length, 0);
  const replies = [];
  state.page = () => new Promise((resolve) => replies.push(resolve));
  const requests = Array.from({ length: 4 }, () => invoke('list-workspaces', { limit: 1 }));
  assert.equal((await invoke('list-sessions', {})).code, 'WORKBENCH_BUSY');
  owner.resetRenderer();
  for (const reply of replies) reply({ items: [workspace], next_cursor: null });
  assert.ok((await Promise.all(requests)).every((result) => result.code === 'WORKBENCH_CANCELLED'));
  const oldCreate = invoke.bind(null, 'create-session');
  owner.close();
  assert.equal(state.calls.length, 0);
  assert.throws(() => oldCreate(sessionRequest));
});

test('bounded history retains unknown requests instead of evicting and replaying them', async (t) => {
  const { invoke, state } = fixture(t);
  state.respond = async () => { throw new Error('lost'); };
  for (let index = 0; index < 256; index++) {
    assert.equal((await invoke('create-session', { ...sessionRequest, requestId: `request_${index}` })).outcome, 'unknown');
  }
  assert.equal((await invoke('create-session', sessionRequest)).code, 'WORKBENCH_HISTORY_FULL');
  assert.equal((await invoke('create-session', { ...sessionRequest, requestId: 'request_0' })).outcome, 'unknown');
  assert.equal(state.calls.length, 256);
});
