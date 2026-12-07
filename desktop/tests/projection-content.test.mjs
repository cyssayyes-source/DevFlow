import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ProjectionContentIpc } from '../dist/electron/main/backend/projectionContentIpc.js';
import { ProjectionContentModel } from '../src/renderer/features/workbench/projectionContentModel.ts';

const reference = { artifact_id: 'projection_one', sha256: 'a'.repeat(64), size_bytes: 7, classification: 'redacted_projection' };
const request = { run_id: 'run_one', artifact_id: reference.artifact_id, sha256: reference.sha256, offset: 0, limit: 2 };
const content = 'a\u{1f600}bc';
function page(req = request) {
  const text = [...content].slice(req.offset, req.offset + req.limit).join('');
  const end = req.offset + [...text].length;
  return { protocol_version: 1, run_id: req.run_id, ...reference, offset: req.offset, next_offset: end < 4 ? end : null,
    total_code_points: 4, text, truncated: end < 4, projection_rule_version: 1 };
}
function setup(t, bind = true) {
  const handlers = new Map();
  const sender = {};
  const context = { calls: [], sender, respond: async (req) => page(req) };
  const reader = { readProjection: (req, signal) => { context.calls.push({ req, signal }); return context.respond(req, signal); } };
  const ipc = new ProjectionContentIpc({ handle: (name, listener) => handlers.set(name, listener), removeHandler: (name) => handlers.delete(name) },
    (event) => event === context.sender);
  if (bind) ipc.bind(reader);
  t.after(() => ipc.close());
  return { ipc, context, handlers, invoke: (...args) => handlers.get('backend:read-projection')(sender, ...args) };
}

test('one fixed display IPC denies foreign callers and unavailable bindings', async (t) => {
  const { context, handlers, invoke } = setup(t, false);
  assert.deepEqual([...handlers.keys()], ['backend:read-projection']);
  assert.equal((await handlers.get('backend:read-projection')({}, request)).code, 'PROJECTION_INVALID_REQUEST');
  assert.equal((await invoke(request)).code, 'PROJECTION_UNAVAILABLE');
  assert.equal(context.calls.length, 0);
});

test('paths, arbitrary URLs, raw classification, invalid pagination and non-JSON input never reach the reader', async (t) => {
  const { context, invoke } = setup(t);
  for (const change of [{ path: 'C:/secret' }, { url: 'http://foreign' }, { classification: 'restricted_raw' },
    { artifact_id: '../secret' }, { offset: -1 }, { offset: 0.1 }, { limit: 16385 }, { limit: 0 }, { offset: 2 ** 53 }, { sha256: 'x' }]) {
    assert.equal((await invoke({ ...request, ...change })).code, 'PROJECTION_INVALID_REQUEST');
  }
  assert.equal((await invoke(request, {})).code, 'PROJECTION_INVALID_REQUEST');
  const accessor = { ...request };
  Object.defineProperty(accessor, 'offset', { enumerable: true, get() { throw new Error('accessor invoked'); } });
  assert.equal((await invoke(accessor)).code, 'PROJECTION_INVALID_REQUEST');
  assert.equal(context.calls.length, 0);
});

test('Unicode page is bound to an immutable copy of the requested identity and range', async (t) => {
  const { context, invoke } = setup(t);
  let resolve;
  context.respond = () => new Promise((done) => { resolve = done; });
  const input = { ...request };
  const pending = invoke(input);
  input.run_id = 'other'; input.offset = 2;
  assert.deepEqual(context.calls[0].req, request);
  resolve(page());
  assert.deepEqual(await pending, { ok: true, page: page() });
});

test('wrong Run/hash/range/classification and malformed responses cannot reach the renderer', async (t) => {
  const { context, invoke } = setup(t);
  for (const changes of [{ run_id: 'other' }, { artifact_id: 'other' }, { sha256: 'b'.repeat(64) }, { offset: 1 },
    { classification: 'restricted_raw' }, { next_offset: 1 }, { text: 'abc' }, { path: 'C:/secret' }]) {
    context.respond = async () => ({ ...page(), ...changes });
    assert.equal((await invoke(request)).code, 'PROJECTION_READ_FAILED');
  }
  context.respond = async () => { throw new Error('Bearer private-token C:/private'); };
  assert.deepEqual(await invoke(request), { ok: false, code: 'PROJECTION_READ_FAILED' });
});

test('two in-flight reads leave lifecycle capacity and navigation suppresses even late successes', async (t) => {
  const { ipc, context, handlers, invoke } = setup(t);
  const resolvers = [];
  context.respond = () => new Promise((resolve) => resolvers.push(resolve));
  const first = invoke(request), second = invoke(request);
  assert.equal((await invoke(request)).code, 'PROJECTION_BUSY');
  ipc.resetRenderer();
  assert.ok(context.calls.every((call) => call.signal.aborted));
  resolvers.forEach((resolve) => resolve(page()));
  assert.equal((await first).code, 'PROJECTION_INTERRUPTED');
  assert.equal((await second).code, 'PROJECTION_INTERRUPTED');
  context.respond = async (req) => page(req);
  assert.equal((await invoke(request)).ok, true);
  ipc.close();
  assert.equal(handlers.size, 0);
});

test('sender replacement during a read suppresses the body', async (t) => {
  const { context, invoke } = setup(t);
  context.respond = async () => { context.sender = {}; return page(); };
  assert.equal((await invoke(request)).code, 'PROJECTION_INTERRUPTED');
});

test('viewer holds one page, uses code-point offsets and rejects cross-page metadata changes', async () => {
  const calls = [];
  const longText = 'a'.repeat(16383) + '\u{1f600}' + 'tail';
  const ref = { ...reference, size_bytes: Buffer.byteLength(longText) };
  let rule = 1;
  const model = new ProjectionContentModel({ readProjection: async (req) => {
    calls.push(req);
    const text = [...longText].slice(req.offset, req.offset + req.limit).join('');
    const end = req.offset + [...text].length;
    return { ok: true, page: { ...page(req), size_bytes: ref.size_bytes, total_code_points: 16388, text,
      next_offset: end < 16388 ? end : null, truncated: end < 16388, projection_rule_version: rule } };
  } }, 'run_one', ref);
  await model.load();
  assert.equal(model.snapshot().page.text.at(-2) + model.snapshot().page.text.at(-1), '\u{1f600}');
  await model.load(model.snapshot().page.next_offset);
  assert.equal(model.snapshot().page.text, 'tail');
  assert.equal(calls[1].offset, 16384);
  rule = 2;
  await model.load(0);
  assert.equal(model.snapshot().code, 'PROJECTION_CONTENT_CHANGED');
  assert.equal(model.snapshot().page, null);
});

test('message references bind the known character count and adopt only stable authenticated byte metadata', async () => {
  const ref = { artifact_id: reference.artifact_id, sha256: reference.sha256, classification: 'redacted_projection', total_code_points: 4 };
  let size = 7;
  const model = new ProjectionContentModel({ readProjection: async (req) => ({ ok: true, page: { ...page(req), size_bytes: size } }) }, 'run_one', ref);
  await model.load();
  assert.equal(model.snapshot().phase, 'ready');
  assert.equal(model.snapshot().page.text, content);
  size = 8;
  await model.load();
  assert.equal(model.snapshot().code, 'PROJECTION_CONTENT_CHANGED');
  const mismatch = new ProjectionContentModel({ readProjection: async (req) => ({ ok: true, page: page(req) }) },
    'run_one', { ...ref, total_code_points: 3 });
  await mismatch.load();
  assert.equal(mismatch.snapshot().page, null);
  assert.equal(mismatch.snapshot().code, 'PROJECTION_CONTENT_CHANGED');
});

test('selection change and unmount invalidate pending content; failures do not leak exceptions', async () => {
  const responses = [];
  const model = new ProjectionContentModel({ readProjection: () => new Promise((resolve) => responses.push(resolve)) }, 'run_one', reference);
  const old = model.load();
  model.cancel();
  responses[0]({ ok: true, page: page({ ...request, limit: 16384 }) });
  await old;
  assert.equal(model.snapshot().page, null);
  const pending = model.load();
  responses[1]({ ok: false, code: 'PROJECTION_READ_FAILED' });
  await pending;
  assert.equal(model.snapshot().phase, 'failed');
  const broken = new ProjectionContentModel({ readProjection: async () => { throw new Error('private'); } }, 'run_one', reference);
  await broken.load();
  assert.equal(broken.snapshot().code, 'PROJECTION_READ_FAILED');
});

test('viewer rejects reference size mismatch and renders a valid empty projection', async () => {
  const invalid = new ProjectionContentModel({ readProjection: async () => ({ ok: true, page: page() }) }, 'run_one', { ...reference, size_bytes: 8 });
  await invalid.load();
  assert.equal(invalid.snapshot().code, 'PROJECTION_CONTENT_CHANGED');
  const empty = new ProjectionContentModel({ readProjection: async () => ({ ok: true, page: { ...page(), size_bytes: 0,
    text: '', total_code_points: 0, next_offset: null, truncated: false } }) }, 'run_one', { ...reference, size_bytes: 0 });
  await empty.load();
  assert.equal(empty.snapshot().phase, 'ready');
});

test('artifact list rule version binds the first content page before display', async () => {
  const model = new ProjectionContentModel({ readProjection: async (req) => ({ ok: true, page: page(req) }) },
    'run_one', { ...reference, projection_rule_version: 2 });
  await model.load();
  assert.equal(model.snapshot().page, null);
  assert.equal(model.snapshot().code, 'PROJECTION_CONTENT_CHANGED');
});
