import assert from 'node:assert/strict';
import test from 'node:test';
import { GenerationWorkspaceSelection } from '../dist/electron/main/backend/generationSelection.js';

const workspace = { id: 'workspace_one', name: 'Project', canonical_root: 'D:\\projects\\original', created_at: '2026-12-07T00:00:00Z' };
const session = { id: 'session_one', workspace_id: workspace.id, title: 'Task', created_at: workspace.created_at,
  archived_at: null, current_run: null };
function deferred() { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; }
function fixture(t) {
  const state = { calls: [], invalidations: 0,
    workspaces: async () => ({ items: [workspace], next_cursor: null }),
    sessions: async () => ({ items: [session], next_cursor: null }) };
  const connection = {
    listWorkspaces: async (query, options) => { state.calls.push({ kind: 'workspace', query, signal: options.signal }); return state.workspaces(query); },
    request: async (request, options) => { assert.equal(request.operation, 'listSessions');
      state.calls.push({ kind: 'session', query: request.query, signal: options.signal });
      return { status: 200, body: await state.sessions(request.query) }; },
  };
  state.owner = { instanceId: 'instance_one', document: {}, connection };
  const selection = new GenerationWorkspaceSelection(() => state.owner, () => { state.invalidations++; });
  t.after(() => selection.close());
  return { state, selection };
}

test('selected root comes only from authenticated metadata; prepare context contains no root identity', async (t) => {
  const { selection, state } = fixture(t);
  assert.equal(selection.current(), null);
  const selected = await selection.select(workspace.id, session.id);
  assert.deepEqual(selected.workspace, workspace);
  assert.deepEqual(selected.session, session);
  assert.equal(selected.context.canonicalRoot, workspace.canonical_root);
  assert.equal(Object.hasOwn(selected.context, 'rootIdentity'), false);
  assert.equal(Object.isFrozen(selected.workspace), true);
  assert.equal(Object.isFrozen(selected.context), true);
  assert.equal(selection.current(), selected);
  assert.equal(state.invalidations, 1);
  assert.deepEqual(state.calls.map((call) => call.kind), ['workspace', 'session']);
  const second = await selection.select(workspace.id, session.id);
  assert.notEqual(second.context.confirmationScope, selected.context.confirmationScope);
});

test('short non-final pages use exact opaque cursors until the selected records are observed', async (t) => {
  const { selection, state } = fixture(t);
  state.workspaces = async (query) => query.cursor ? { items: [workspace], next_cursor: null } : { items: [], next_cursor: 'workspace_cursor' };
  state.sessions = async (query) => query.cursor ? { items: [session], next_cursor: null } : { items: [], next_cursor: 'session_cursor' };
  await selection.select(workspace.id, session.id);
  assert.deepEqual(state.calls.map((call) => call.query), [
    { limit: 100 }, { limit: 100, cursor: 'workspace_cursor' }, { limit: 100 }, { limit: 100, cursor: 'session_cursor' },
  ]);
});

test('missing, archived and foreign-workspace sessions refuse selection', async (t) => {
  for (const item of [null, { ...session, archived_at: session.created_at }, { ...session, workspace_id: 'another_workspace' }]) {
    const { selection, state } = fixture(t);
    state.sessions = async () => ({ items: item ? [item] : [], next_cursor: null });
    await assert.rejects(selection.select(workspace.id, session.id), { code: item ? 'GENERATION_SELECTION_INVALID' : 'GENERATION_SELECTION_NOT_FOUND' });
    assert.equal(selection.current(), null);
  }
});

test('malformed pages and invalid IDs cannot provide a trusted selection', async (t) => {
  const { selection, state } = fixture(t);
  await assert.rejects(selection.select('../forged', session.id), { code: 'GENERATION_SELECTION_INVALID' });
  assert.equal(state.calls.length, 0);
  state.workspaces = async () => ({ items: [{ ...workspace, rootIdentity: 'renderer_forgery' }], next_cursor: null });
  await assert.rejects(selection.select(workspace.id, session.id));
  assert.equal(state.calls.length, 1);
  assert.equal(selection.current(), null);
});

test('document, backend instance and connection changes discard late authenticated replies', async (t) => {
  for (const change of ['document', 'instanceId', 'connection']) {
    const { selection, state } = fixture(t), barrier = deferred();
    state.workspaces = () => barrier.promise;
    const pending = selection.select(workspace.id, session.id);
    state.owner = { ...state.owner, [change]: change === 'instanceId' ? 'instance_two' : {} };
    barrier.resolve({ items: [workspace], next_cursor: null });
    await assert.rejects(pending, { code: 'GENERATION_SELECTION_CHANGED' });
    assert.equal(selection.current(), null);
    assert.equal(state.calls.length, 1);
  }
});

test('a newer selection wins and aborts the original read without publishing its reply', async (t) => {
  const { selection, state } = fixture(t), barrier = deferred();
  state.workspaces = () => barrier.promise;
  const old = selection.select(workspace.id, session.id);
  state.workspaces = async () => ({ items: [workspace], next_cursor: null });
  const selected = await selection.select(workspace.id, session.id);
  assert.equal(state.calls[0].signal.aborted, true);
  barrier.resolve({ items: [workspace], next_cursor: null });
  await assert.rejects(old, { code: 'GENERATION_SELECTION_CHANGED' });
  assert.equal(selection.current(), selected);
});

test('navigation invalidation clears published context and close refuses new reads', async (t) => {
  const { selection, state } = fixture(t);
  await selection.select(workspace.id, session.id);
  state.owner = { ...state.owner, document: {} };
  assert.equal(selection.current(), null);
  selection.invalidate();
  selection.close();
  await assert.rejects(selection.select(workspace.id, session.id), { code: 'GENERATION_CLOSED' });
  assert.equal(state.calls.length, 2);
});

test('page traversal rejects repeated cursors and stops at the fixed work bound', async (t) => {
  for (const repeated of [true, false]) {
    const { selection, state } = fixture(t);
    let page = 0;
    state.workspaces = async () => ({ items: [], next_cursor: repeated ? 'same_cursor' : `cursor_${++page}` });
    await assert.rejects(selection.select(workspace.id, session.id), { code: 'GENERATION_SELECTION_LIMIT' });
    assert.equal(state.calls.length, repeated ? 2 : 64);
    assert.equal(selection.current(), null);
  }
});
