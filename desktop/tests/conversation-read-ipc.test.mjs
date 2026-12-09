import assert from 'node:assert/strict';
import test from 'node:test';
import { ConversationReadIpc } from '../dist/electron/main/backend/conversationReadIpc.js';
import { BackendHttpError } from '../dist/electron/main/backend/httpTransport.js';
import { snapshot, selection } from './logical-observation-fixtures.mjs';
import { runActionState } from './run-actions-fixtures.mjs';

const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };
function fixture(t) {
  const handlers = new Map(), sender = {}, value = snapshot();
  const state = { valid: true, calls: [], body: value, responder: null };
  const transport = { observationProtocol: 'logical-observation.v1', request: async (request, options) => {
    state.calls.push(request);
    if (state.responder) return state.responder(request, options);
    return { status: 200, body: request.operation === 'listMessages'
      ? { items: value.messages.items, next_cursor: null } : state.body };
  } };
  state.primary = transport;
  state.legacy = undefined;
  const owner = new ConversationReadIpc({ handle: (name, handler) => handlers.set(name, handler), removeHandler: (name) => handlers.delete(name) },
    (event) => sender === event && state.valid, () => state.primary, () => state.legacy);
  t.after(() => owner.close());
  return { owner, state, value, handlers, invoke: (name, ...args) => handlers.get(`conversation:${name}`)(sender, ...args) };
}

test('session history reads original message pages and Run facts without opening a live subscription', async (t) => {
  const { invoke, state, value } = fixture(t);
  const page = await invoke('list-messages', { sessionId: value.run.session_id, limit: 50 });
  assert.equal(page.ok, true);
  assert.equal(page.page.items[0].id, value.messages.items[0].id);
  const result = await invoke('get-run', selection(value));
  assert.equal(result.ok, true);
  assert.deepEqual(result.snapshot, value);
  assert.deepEqual(state.calls.map((request) => request.operation), ['listMessages', 'getRun']);
});

test('foreign callers, arbitrary operations, invalid cursors and overlarge pages cannot dispatch', async (t) => {
  const { invoke, state, value, handlers } = fixture(t);
  assert.equal((await handlers.get('conversation:get-run')({}, selection(value))).code, 'CONVERSATION_INVALID_REQUEST');
  for (const query of [{ sessionId: value.run.session_id, limit: 101 }, { sessionId: '../other' },
    { sessionId: value.run.session_id, cursor: 'a/b' }, { sessionId: value.run.session_id, operation: 'cancelRun' }]) {
    assert.equal((await invoke('list-messages', query)).code, 'CONVERSATION_INVALID_REQUEST');
  }
  assert.equal((await invoke('get-run', { ...selection(value), version: 3 })).code, 'CONVERSATION_INVALID_REQUEST');
  assert.equal(state.calls.length, 0);
});

test('response identity, duplicate messages and repeated cursors are rejected', async (t) => {
  const { invoke, state, value } = fixture(t);
  assert.equal((await invoke('get-run', { ...selection(value), workspaceId: 'another_workspace' })).code, 'CONVERSATION_OWNER_MISMATCH');
  assert.equal((await invoke('list-messages', { sessionId: 'another_session' })).code, 'CONVERSATION_OWNER_MISMATCH');
  const message = value.messages.items[0];
  state.responder = async () => ({ status: 200, body: { items: [message, message], next_cursor: null } });
  assert.equal((await invoke('list-messages', { sessionId: value.run.session_id })).code, 'CONVERSATION_READ_FAILED');
  state.responder = async () => ({ status: 200, body: { items: [message], next_cursor: message.id } });
  assert.equal((await invoke('list-messages', { sessionId: value.run.session_id, cursor: message.id })).ok, false);
});

test('only two reads can be in flight; renderer reset and owner changes discard late pages', async (t) => {
  for (const boundary of ['reset', 'connection', 'sender', 'close']) {
    const { invoke, state, value, owner } = fixture(t);
    const response = deferred();
    state.responder = () => response.promise;
    const one = invoke('get-run', selection(value));
    const two = invoke('get-run', selection(value));
    assert.equal((await invoke('get-run', selection(value))).code, 'CONVERSATION_BUSY');
    if (boundary === 'reset') owner.resetRenderer();
    if (boundary === 'connection') state.primary = { ...state.primary };
    if (boundary === 'sender') state.valid = false;
    if (boundary === 'close') owner.close();
    response.resolve({ status: 200, body: value });
    assert.equal((await one).code, 'CONVERSATION_CANCELLED');
    assert.equal((await two).code, 'CONVERSATION_CANCELLED');
  }
});

test('unrelated errors never trigger a fallback request', async (t) => {
  const { invoke, state, value } = fixture(t);
  let legacyCalls = 0;
  state.legacy = { observationProtocol: 'frozen-v2', request: async () => { legacyCalls++; throw new Error('unexpected'); } };
  state.responder = async () => { throw new BackendHttpError(409, { request_id: 'request_test', error: {
    code: 'CONFLICT', message: 'Conflict', retryable: false, details: {},
  } }); };
  assert.equal((await invoke('get-run', selection(value))).ok, false);
  assert.equal(legacyCalls, 0);
});

test('authenticated immutable protocol mismatch reads a legacy Run without switching live observation', async (t) => {
  const { invoke, state } = fixture(t);
  const value = runActionState('succeeded').snapshot;
  let legacyCalls = 0;
  const originalPrimary = state.primary;
  state.legacy = { observationProtocol: 'frozen-v2', request: async (request) => {
    legacyCalls++; assert.equal(request.id, value.run.id); return { status: 200, body: value };
  } };
  state.responder = async () => { throw new BackendHttpError(409, { request_id: 'request_test', error: {
    code: 'RUN_OBSERVATION_PROTOCOL_MISMATCH', message: 'Protocol mismatch', retryable: false, details: {},
  } }); };
  const result = await invoke('get-run', selection(value));
  assert.equal(result.ok, true); assert.deepEqual(result.snapshot, value);
  assert.equal(legacyCalls, 1); assert.equal(state.calls.length, 1); assert.equal(state.primary, originalPrimary);
});
