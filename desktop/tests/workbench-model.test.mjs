import assert from 'node:assert/strict';
import { test } from 'node:test';
import { WorkbenchPageModel, readSessionDrafts, serverDraftKey, updateSessionDraft } from '../src/renderer/features/workbench/workbenchModel.ts';

const ok = (ids, cursor = null) => ({ ok: true, page: { items: ids.map((id) => ({ id })), next_cursor: cursor } });
const deferred = () => { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; };

test('catalog pages retain bounded data and navigate explicitly with original opaque cursors', async () => {
  const queries = [];
  const model = new WorkbenchPageModel(async (query) => { queries.push(query); return query.cursor === 'second' ? ok(['b'], 'third') : ok(['a'], 'second'); });
  await model.load();
  await model.load('next');
  assert.deepEqual(model.snapshot().items, [{ id: 'b' }]);
  assert.equal(model.snapshot().page, 2);
  await model.load('previous');
  assert.equal(model.snapshot().page, 1);
  await model.load('next');
  assert.equal(model.snapshot().error, null);
  assert.deepEqual(queries, [{ limit: 50 }, { cursor: 'second', limit: 50 }, { limit: 50 }, { cursor: 'second', limit: 50 }]);
});

test('refresh and cancellation retire old replies without discarding the current page', async () => {
  const old = deferred();
  let calls = 0;
  const model = new WorkbenchPageModel(() => ++calls === 1 ? old.promise : Promise.resolve(ok(['fresh'])));
  const first = model.load();
  await model.load();
  old.resolve(ok(['stale']));
  await first;
  assert.deepEqual(model.snapshot().items, [{ id: 'fresh' }]);
  const pending = deferred();
  const cancelled = new WorkbenchPageModel(() => pending.promise);
  const task = cancelled.load(); cancelled.cancel(); pending.resolve(ok(['late'])); await task;
  assert.deepEqual(cancelled.snapshot().items, []);
  assert.equal(cancelled.snapshot().loading, false);
});

test('duplicate IDs, repeated cursors and overlapping pages leave prior facts unchanged', async () => {
  let response = ok(['a'], 'next');
  const model = new WorkbenchPageModel(async () => response);
  await model.load();
  for (const invalid of [ok(['b', 'b']), ok(['b'], 'next'), ok(['a'])]) {
    response = invalid; await model.load('next');
    assert.equal(model.snapshot().error, 'WORKBENCH_READ_FAILED');
    assert.deepEqual(model.snapshot().items, [{ id: 'a' }]);
  }
  response = ok(['b']); await model.load('next');
  assert.deepEqual(model.snapshot().items, [{ id: 'b' }]);
});

test('cursor expiry requires explicit refresh; reads are not automatically retried', async () => {
  let count = 0;
  let response = ok(['a'], 'next');
  const model = new WorkbenchPageModel(async () => { count += 1; return response; });
  await model.load(); response = { ok: false, code: 'INVALID_WORKBENCH_CURSOR' }; await model.load('next');
  assert.equal(count, 2);
  assert.equal(model.snapshot().error, 'INVALID_WORKBENCH_CURSOR');
  response = ok(['new']); await model.load();
  assert.equal(model.snapshot().page, 1);
  assert.deepEqual(model.snapshot().items, [{ id: 'new' }]);
});

test('draft persistence has an independent key and refuses overflow without evicting other drafts', () => {
  assert.notEqual(serverDraftKey, 'devflow.workbench.v1');
  const entries = updateSessionDraft([], 'session_1', 'draft');
  assert.deepEqual(readSessionDrafts(JSON.stringify(entries)), entries);
  const hundred = Array.from({ length: 100 }, (_, index) => ({ sessionId: `s${index}`, text: 'keep' }));
  assert.throws(() => updateSessionDraft(hundred, 'new', 'new'), /DRAFT_STORAGE_FULL/);
  assert.equal(hundred.length, 100);
  assert.throws(() => updateSessionDraft(entries, 'session_1', 'x'.repeat(20_001)), /DRAFT_LIMIT/);
  assert.deepEqual(updateSessionDraft(entries, 'session_1', ''), []);
  for (const value of ['not-json', '[{"sessionId":"s","text":"a"},{"sessionId":"s","text":"b"}]', '[{"sessionId":"../path","text":"a"}]']) {
    assert.throws(() => readSessionDrafts(value));
  }
});
