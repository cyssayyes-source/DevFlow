import assert from 'node:assert/strict';
import test from 'node:test';
import { ConversationHistoryModel } from '../src/renderer/features/workbench/conversationHistoryModel.ts';

const message = (id, run_id) => ({ id, run_id, role: 'user', status: 'final', usage_class: 'process' });
const snapshot = (id, version = 1) => ({ run: { id, session_id: 'session_one', workspace_id: 'workspace_one', version, status: 'succeeded' } });
const fixture = (read) => {
  const calls = [];
  const bridge = { listSessionMessages: read,
    async getSessionRunSnapshot(selection) { calls.push(selection); return { ok: true, snapshot: snapshot(selection.runId) }; } };
  return { model: new ConversationHistoryModel(bridge, 'session_one', 'workspace_one'), calls, bridge };
};
test('session pagination appends consecutive turns and independently binds each terminal Run', async () => {
  const f = fixture(async ({ cursor }) => ({ ok: true, page: cursor
    ? { items: [message('message_two', 'run_two')], next_cursor: null }
    : { items: [message('message_one', 'run_one')], next_cursor: 'message_one' } }));
  await f.model.load(); await f.model.load('next');
  assert.deepEqual(f.model.snapshot().messages.map((item) => item.id), ['message_one', 'message_two']);
  assert.equal(f.model.snapshot().runs.size, 2); assert.equal(f.model.snapshot().next, false);
  assert.equal(f.calls.length, 2);
  assert.ok(f.calls.every((item) => item.sessionId === 'session_one' && item.workspaceId === 'workspace_one'));
});
test('a snapshot from another session cannot establish a historical formal result', async () => {
  const f = fixture(async () => ({ ok: true, page: { items: [message('one', 'run_one')], next_cursor: null } }));
  f.bridge.getSessionRunSnapshot = async () => ({ ok: true, snapshot: { run: { ...snapshot('run_one').run, session_id: 'foreign' } } });
  await f.model.load();
  assert.equal(f.model.snapshot().runs.size, 0); assert.equal(f.model.snapshot().error, 'CONVERSATION_RUN_MISMATCH');
});
test('navigation retires late historical reads', async () => {
  let release;
  const f = fixture(() => new Promise((resolve) => { release = resolve; }));
  const pending = f.model.load(); f.model.cancel();
  release({ ok: true, page: { items: [message('one', 'run_one')], next_cursor: null } });
  await pending; assert.equal(f.model.snapshot().messages.length, 0); assert.equal(f.calls.length, 0);
});
test('a one-shot historical read cannot overwrite a newer live observation', async () => {
  let release;
  const f = fixture(async () => ({ ok: true, page: { items: [message('one', 'run_one')], next_cursor: null } }));
  f.bridge.getSessionRunSnapshot = () => new Promise((resolve) => { release = resolve; });
  const pending = f.model.load(); await new Promise((resolve) => setImmediate(resolve));
  f.model.remember({ selection: { runId: 'run_one', sessionId: 'session_one', workspaceId: 'workspace_one' },
    snapshot: snapshot('run_one', 5), connection: 'streaming', stale: false, error: null });
  release({ ok: true, snapshot: snapshot('run_one', 2) }); await pending;
  assert.equal(f.model.snapshot().runs.get('run_one').snapshot.run.version, 5);
});
test('late snapshots with the same Run version cannot replace newer accounting events or live ownership', async () => {
  let release;
  const f = fixture(async () => ({ ok: true, page: { items: [message('one', 'run_one')], next_cursor: null } }));
  f.bridge.getSessionRunSnapshot = () => new Promise((resolve) => { release = resolve; });
  const pending = f.model.load(); await new Promise((resolve) => setImmediate(resolve));
  const live = { selection: { runId: 'run_one', sessionId: 'session_one', workspaceId: 'workspace_one' },
    snapshot: { run: { ...snapshot('run_one', 5).run, last_event_seq: 20 } }, connection: 'streaming', stale: false, error: null };
  f.model.remember(live);
  release({ ok: true, snapshot: { run: { ...live.snapshot.run, last_event_seq: 19 } } }); await pending;
  assert.equal(f.model.snapshot().runs.get('run_one'), live);
});

test('repeated cursors retain the last confirmed page and stop the history read', async () => {
  const f = fixture(async ({ cursor }) => ({ ok: true, page: { items: [message(cursor ? 'two' : 'one', 'run_one')], next_cursor: 'same_cursor' } }));
  await f.model.load(); await f.model.load('next');
  assert.deepEqual(f.model.snapshot().messages.map((item) => item.id), ['one']);
  assert.equal(f.model.snapshot().error, 'WORKBENCH_READ_FAILED');
});
