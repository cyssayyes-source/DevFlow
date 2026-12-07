import assert from 'node:assert/strict';
import test from 'node:test';
import { readSelectedSession } from '../src/renderer/features/workbench/sessionRefresh.ts';

const target = { sessionId: 'session_original', workspaceId: 'workspace_original' };
const session = (id, extra = {}) => ({ id, workspace_id: target.workspaceId, title: id, created_at: '2026-12-08T00:00:00Z',
  archived_at: null, current_run: null, ...extra });
const page = (items, cursor = null) => ({ ok: true, page: { items, next_cursor: cursor } });
const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };

test('selected Session is found on a later page without replacing the visible catalog or original query', async () => {
  const original = session(target.sessionId, { current_run: { id: 'new_run', status: 'running' } }), queries = [];
  const result = await readSelectedSession(async (query) => { queries.push(query);
    return query.cursor ? page([original]) : page([session('another')], 'page_two'); }, target, () => true);
  assert.deepEqual(queries, [{ limit: 100 }, { limit: 100, cursor: 'page_two' }]);
  assert.deepEqual(result, { ok: true, session: original });
  result.session.title = 'local'; assert.equal(original.title, target.sessionId);
});

test('selection replacement while a read is held suppresses the late result and further pages', async () => {
  const held = deferred(); let current = true, count = 0;
  const pending = readSelectedSession(async () => { count++; return held.promise; }, target, () => current);
  current = false; held.resolve(page([session(target.sessionId)], 'another_page'));
  assert.deepEqual(await pending, { ok: false, code: 'WORKBENCH_SELECTION_CHANGED' }); assert.equal(count, 1);
});

test('foreign workspace, missing record and producer failure never substitute a current Session', async () => {
  assert.deepEqual(await readSelectedSession(async () => page([session(target.sessionId, { workspace_id: 'foreign' })]), target, () => true),
    { ok: false, code: 'WORKBENCH_SELECTION_MISMATCH' });
  assert.deepEqual(await readSelectedSession(async () => page([]), target, () => true), { ok: false, code: 'WORKBENCH_SELECTION_NOT_FOUND' });
  assert.deepEqual(await readSelectedSession(async () => ({ ok: false, code: 'INVALID_WORKBENCH_CURSOR' }), target, () => true),
    { ok: false, code: 'INVALID_WORKBENCH_CURSOR' });
});

test('duplicate pages, cyclic cursors and oversized pages are rejected instead of searching indefinitely', async () => {
  for (const rows of [page([session('duplicate'), session('duplicate')]), page(Array.from({ length: 101 }, (_, i) => session(`row_${i}`)))]) {
    assert.deepEqual(await readSelectedSession(async () => rows, target, () => true), { ok: false, code: 'WORKBENCH_READ_FAILED' });
  }
  for (const repeated of ['cursor', 'row']) {
    let count = 0;
    const result = await readSelectedSession(async () => {
      count++; return page([session(repeated === 'row' ? 'duplicate' : `row_${count}`)], repeated === 'cursor' ? 'same' : `cursor_${count}`);
    }, target, () => true);
    assert.deepEqual(result, { ok: false, code: 'WORKBENCH_READ_FAILED' }); assert.equal(count, 2);
  }
});

test('page and wall time bounds stop reads without automatic cursor restart', async () => {
  let count = 0;
  assert.deepEqual(await readSelectedSession(async () => page([session(`row_${++count}`)], `cursor_${count}`), target, () => true, () => 0),
    { ok: false, code: 'WORKBENCH_SELECTION_LIMIT' }); assert.equal(count, 64);
  let clock = 0; count = 0;
  assert.deepEqual(await readSelectedSession(async () => { count++; clock = 5000; return page([session(target.sessionId)]); }, target, () => true, () => clock),
    { ok: false, code: 'WORKBENCH_SELECTION_LIMIT' }); assert.equal(count, 1);
});
