import assert from 'node:assert/strict';
import { test } from 'node:test';
import { RunPageIpc } from '../dist/electron/main/backend/runPageIpc.js';
import { BackendHttpError } from '../dist/electron/main/backend/httpTransport.js';
import { RunPageModel } from '../src/renderer/features/workbench/runPageModel.ts';
import { questionState } from './human-interaction-fixtures.mjs';

function setup(t, bind = true) {
  const state = questionState();
  state.snapshot.next_tools_cursor = 'private_cursor_1';
  state.snapshot.next_changes_cursor = 'private_changes_1';
  state.snapshot.messages.next_cursor = state.snapshot.messages.items[0].id;
  const handlers = new Map();
  const sender = {};
  const context = { state, sender, calls: [], respond: async () => ({ status: 200, body: { ...state.snapshot, next_tools_cursor: null } }) };
  const owner = new RunPageIpc({ handle: (name, handler) => handlers.set(name, handler), removeHandler: (name) => handlers.delete(name) },
    (event) => event === context.sender, () => context.state);
  if (bind) owner.bind({ request: async (request, options) => { context.calls.push({ request, options }); return context.respond(request, options); } });
  t.after(() => owner.close());
  const request = { runId: state.selection.runId, version: state.snapshot.run.version, sequence: state.snapshot.run.last_event_seq,
    collection: 'tools', direction: 'next', page: 0 };
  return { owner, handlers, context, request, invoke: (...args) => handlers.get('backend:read-run-page')(sender, ...args) };
}

test('fixed page IPC rejects foreign senders, injected cursors/URLs and unavailable binding', async (t) => {
  const { handlers, context, request, invoke } = setup(t, false);
  assert.deepEqual([...handlers.keys()], ['backend:read-run-page']);
  assert.equal((await handlers.get('backend:read-run-page')({}, request)).code, 'RUN_PAGE_INVALID');
  for (const extra of [{ cursor: 'injected' }, { url: 'http://foreign' }, { version: 1.5 }, { sequence: -1 },
    { collection: 'artifacts' }, { direction: 'first', page: 1 }, { runId: '../private' }]) {
    assert.equal((await invoke({ ...request, ...extra })).code, 'RUN_PAGE_INVALID');
  }
  const getter = { ...request };
  Object.defineProperty(getter, 'page', { enumerable: true, get() { throw new Error('getter invoked'); } });
  assert.equal((await invoke(getter)).code, 'RUN_PAGE_INVALID');
  assert.equal((await invoke(request)).code, 'RUN_PAGE_UNAVAILABLE');
  assert.equal(context.calls.length, 0);
});

test('main owns cursor, rejects duplicate page advancement and resets first page without network', async (t) => {
  const { context, request, invoke } = setup(t);
  const result = await invoke(request);
  assert.equal(result.value.page, 1);
  assert.equal(result.value.hasMore, false);
  assert.ok(!JSON.stringify(result).includes('private_cursor'));
  assert.deepEqual(context.calls[0].request, { operation: 'getRun', id: request.runId, query: { tools_cursor: 'private_cursor_1', limit: 50 } });
  assert.equal((await invoke(request)).code, 'RUN_PAGE_CHANGED');
  assert.equal((await invoke({ ...request, page: 1 })).code, 'RUN_PAGE_END');
  assert.equal((await invoke({ ...request, direction: 'first' })).value.page, 0);
  assert.equal(context.calls.length, 1);
});

test('stale/foreign/revised selection never dispatches paging', async (t) => {
  const { context, request, invoke } = setup(t);
  for (const mutation of [{ stale: true }, { snapshot: null }, { selection: { ...context.state.selection, runId: 'foreign' } }]) {
    const before = context.state;
    context.state = { ...before, ...mutation };
    assert.equal((await invoke(request)).code, 'RUN_PAGE_CHANGED');
    context.state = before;
  }
  assert.equal((await invoke({ ...request, version: request.version + 1 })).code, 'RUN_PAGE_CHANGED');
  assert.equal(context.calls.length, 0);
});

test('advanced server snapshot, repeated cursor and malformed pages never replace cursor', async (t) => {
  const { context, request, invoke } = setup(t);
  context.respond = async () => ({ status: 200, body: { ...context.state.snapshot,
    run: { ...context.state.snapshot.run, last_event_seq: request.sequence + 1 } } });
  assert.equal((await invoke(request)).code, 'RUN_PAGE_CHANGED');
  context.respond = async () => ({ status: 200, body: context.state.snapshot });
  assert.equal((await invoke(request)).code, 'RUN_PAGE_FAILED');
  context.respond = async () => ({ status: 200, body: { ...context.state.snapshot, token: 'private' } });
  assert.equal((await invoke(request)).code, 'RUN_PAGE_FAILED');
  context.respond = async () => { throw new BackendHttpError(409, {}); };
  assert.equal((await invoke(request)).code, 'RUN_PAGE_CHANGED');
  context.respond = async () => ({ status: 200, body: { ...context.state.snapshot, next_tools_cursor: null } });
  assert.equal((await invoke(request)).value.page, 1);
});

test('two reads maximum, one per collection; navigation aborts and suppresses late success', async (t) => {
  const { owner, context, request, invoke } = setup(t);
  const resolve = [];
  context.respond = () => new Promise((done) => resolve.push(done));
  const first = invoke(request), second = invoke({ ...request, collection: 'changes' });
  assert.equal((await invoke(request)).code, 'RUN_PAGE_BUSY');
  assert.equal((await invoke({ ...request, collection: 'messages' })).code, 'RUN_PAGE_BUSY');
  owner.resetRenderer();
  assert.ok(context.calls.every((call) => call.options.signal.aborted));
  resolve.forEach((done) => done({ status: 200, body: { ...context.state.snapshot, next_tools_cursor: null, next_changes_cursor: null } }));
  assert.equal((await first).code, 'RUN_PAGE_INTERRUPTED');
  assert.equal((await second).code, 'RUN_PAGE_INTERRUPTED');
});

test('a new authoritative event or sender during fetch prevents page delivery', async (t) => {
  const { context, request, invoke } = setup(t);
  context.respond = async () => {
    const body = structuredClone(context.state.snapshot);
    context.state.snapshot.run.last_event_seq += 1;
    return { status: 200, body: { ...body, next_tools_cursor: null } };
  };
  assert.equal((await invoke(request)).code, 'RUN_PAGE_CHANGED');
  context.state.snapshot.run.last_event_seq = request.sequence;
  context.respond = async () => {
    context.sender = {};
    return { status: 200, body: { ...context.state.snapshot, next_tools_cursor: null } };
  };
  assert.equal((await invoke(request)).code, 'RUN_PAGE_INTERRUPTED');
});

test('Session message pages filter other Runs and recheck original Run snapshot', async (t) => {
  const { context, request, invoke } = setup(t);
  const same = { ...context.state.snapshot.messages.items[0], id: 'message_second' };
  const foreign = { ...same, id: 'message_foreign', run_id: 'run_foreign' };
  context.respond = async (input) => ({ status: 200, body: input.operation === 'listMessages'
    ? { items: [same, foreign], next_cursor: 'message_foreign' } : context.state.snapshot });
  const result = await invoke({ ...request, collection: 'messages' });
  assert.deepEqual(result.value.items, [same]);
  assert.equal(result.value.hasMore, true);
  assert.deepEqual(context.calls.map(({ request: input }) => input.operation), ['listMessages', 'getRun']);
  context.respond = async (input) => ({ status: 200, body: input.operation === 'listMessages'
    ? { items: [same], next_cursor: null }
    : { ...context.state.snapshot, run: { ...context.state.snapshot.run, last_event_seq: request.sequence + 1 } } });
  assert.equal((await invoke({ ...request, collection: 'messages', page: 1 })).code, 'RUN_PAGE_CHANGED');
});

test('renderer retains one page and resets main position after remount', async () => {
  const calls = [];
  const binding = { runId: 'run_one', version: 2, sequence: 3, collection: 'tools' };
  const model = new RunPageModel({ readRunPage: async (request) => {
    calls.push(request);
    return { ok: true, value: { ...binding, page: request.direction === 'first' ? 0 : request.page + 1, hasMore: true, items: [] } };
  } }, binding);
  await model.load('next');
  assert.deepEqual(calls.map((call) => [call.direction, call.page]), [['first', 0], ['next', 0]]);
  await model.load('next');
  assert.equal(model.snapshot().value.page, 2);
  model.cancel();
  await model.load('next');
  assert.equal(model.snapshot().value.page, 1);
});

test('renderer discards retired reads and rejects wrong bindings without exposing exception text', async () => {
  const binding = { runId: 'run_one', version: 2, sequence: 3, collection: 'tools' };
  let resolve;
  const model = new RunPageModel({ readRunPage: () => new Promise((done) => { resolve = done; }) }, binding);
  const first = model.load('first');
  model.cancel();
  resolve({ ok: true, value: { ...binding, page: 0, hasMore: false, items: [] } });
  await first;
  assert.equal(model.snapshot().value, null);
  const second = model.load('first');
  resolve({ ok: true, value: { ...binding, version: 99, page: 0, hasMore: false, items: [] } });
  await second;
  assert.equal(model.snapshot().error, 'RUN_PAGE_FAILED');
  assert.equal(model.snapshot().value, null);
});
