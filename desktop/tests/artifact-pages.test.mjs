import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { RunPageIpc } from '../dist/electron/main/backend/runPageIpc.js';
import { BackendHttpTransport } from '../dist/electron/main/backend/httpTransport.js';
import { RunPageModel } from '../src/renderer/features/workbench/runPageModel.ts';
import { codec, questionState } from './human-interaction-fixtures.mjs';

function setup(t) {
  const state = questionState();
  const artifact = { id: 'projection_log', run_id: state.selection.runId, kind: 'process_output',
    content_hash: 'a'.repeat(64), size: 15, created_at: '2026-12-05T00:00:00Z',
    classification: 'redacted_projection', source_artifact_id: 'raw_log', projection_rule_version: 1, display_name: 'Test output' };
  const handlers = new Map();
  const sender = {};
  const context = { state, sender, enabled: true, calls: [], respond: undefined };
  context.respond = async (request) => ({ status: 200, body: request.operation === 'getRun' ? context.state.snapshot
    : { items: [{ ...artifact, id: request.query.cursor ? 'projection_second' : artifact.id }], next_cursor: request.query.cursor ? null : 'private_cursor' } });
  const transport = { request: async (request, options) => { context.calls.push({ request, options }); return context.respond(request, options); } };
  const owner = new RunPageIpc({ handle: (key, handler) => handlers.set(key, handler), removeHandler: (key) => handlers.delete(key) },
    (event) => event === context.sender, () => context.state, () => context.enabled ? transport : undefined);
  owner.bind(transport);
  t.after(() => owner.close());
  const request = { runId: state.selection.runId, version: state.snapshot.run.version, sequence: state.snapshot.run.last_event_seq,
    collection: 'artifacts', direction: 'first', page: 0 };
  return { artifact, context, owner, request, handlers, invoke: (...args) => handlers.get('backend:read-run-page')(sender, ...args) };
}

test('artifact pages require their own trusted capability and fixed validated request', async (t) => {
  const { context, request, handlers, invoke } = setup(t);
  context.enabled = false;
  assert.deepEqual(await invoke(request), { ok: false, code: 'RUN_PAGE_UNAVAILABLE' });
  context.enabled = true;
  assert.equal((await handlers.get('backend:read-run-page')({}, request)).code, 'RUN_PAGE_INVALID');
  for (const extra of [{ cursor: 'chosen' }, { classification: 'restricted_raw' }, { path: 'C:/private' },
    { operation: 'getRun' }, { direction: 'first', page: 1 }, { sequence: -1 }]) {
    assert.equal((await invoke({ ...request, ...extra })).code, 'RUN_PAGE_INVALID');
  }
  context.state = { ...context.state, stale: true };
  assert.equal((await invoke(request)).code, 'RUN_PAGE_CHANGED');
  assert.equal(context.calls.length, 0);
});

test('artifact first/next/reload uses fixed HTTP operations and retains the cursor only in main', async (t) => {
  const { context, request, invoke } = setup(t);
  assert.equal((await invoke({ ...request, direction: 'next' })).code, 'RUN_PAGE_CHANGED');
  const first = await invoke(request);
  assert.equal(first.value.items[0].id, 'projection_log');
  assert.equal(first.value.page, 0);
  assert.equal(first.value.hasMore, true);
  assert.ok(!JSON.stringify(first).includes('private_cursor'));
  const second = await invoke({ ...request, direction: 'next' });
  assert.equal(second.value.items[0].id, 'projection_second');
  assert.equal(second.value.page, 1);
  assert.equal(second.value.hasMore, false);
  assert.equal((await invoke({ ...request, direction: 'next' })).code, 'RUN_PAGE_CHANGED');
  assert.equal((await invoke({ ...request, direction: 'next', page: 1 })).code, 'RUN_PAGE_END');
  assert.equal((await invoke(request)).value.page, 0);
  assert.deepEqual(context.calls.map(({ request: value }) => value), [
    { operation: 'listArtifacts', id: request.runId, query: { limit: 50 } }, { operation: 'getRun', id: request.runId },
    { operation: 'listArtifacts', id: request.runId, query: { limit: 50, cursor: 'private_cursor' } }, { operation: 'getRun', id: request.runId },
    { operation: 'listArtifacts', id: request.runId, query: { limit: 50 } }, { operation: 'getRun', id: request.runId },
  ]);
});

test('raw, foreign, duplicate, unsafe metadata and schema extensions never reach the renderer', async (t) => {
  const { artifact, context, request, invoke } = setup(t);
  for (const item of [{ ...artifact, classification: 'restricted_raw' }, { ...artifact, run_id: 'foreign' },
    { ...artifact, source_artifact_id: artifact.id }, { ...artifact, content_hash: 'bad' },
    { ...artifact, size: Number.MAX_SAFE_INTEGER + 1 }, { ...artifact, projection_rule_version: 0 }, { ...artifact, path: 'C:/private' }]) {
    context.respond = async () => ({ status: 200, body: { items: [item], next_cursor: null } });
    assert.equal((await invoke(request)).code, 'RUN_PAGE_FAILED');
  }
  context.respond = async () => ({ status: 200, body: { items: [artifact, artifact], next_cursor: null } });
  assert.equal((await invoke(request)).code, 'RUN_PAGE_FAILED');
  context.respond = async () => ({ status: 200, body: {
    items: Array.from({ length: 51 }, (_, index) => ({ ...artifact, id: `projection_${index}` })), next_cursor: null } });
  assert.equal((await invoke(request)).code, 'RUN_PAGE_FAILED');
  assert.ok(context.calls.every(({ request: value }) => value.operation === 'listArtifacts'));
});

test('revised server facts, owner replacement, and capability revocation suppress otherwise valid pages', async (t) => {
  const { artifact, context, request, invoke } = setup(t);
  const original = context.state;
  for (const change of ['server', 'owner', 'capability']) {
    context.enabled = true;
    context.state = original;
    context.respond = async (input) => {
      if (input.operation === 'listArtifacts') return { status: 200, body: { items: [artifact], next_cursor: null } };
      if (change === 'owner') context.state = { ...original, selection: { ...original.selection } };
      if (change === 'capability') context.enabled = false;
      return { status: 200, body: change === 'server'
        ? { ...original.snapshot, run: { ...original.snapshot.run, last_event_seq: request.sequence + 1 } } : original.snapshot };
    };
    assert.equal((await invoke(request)).code, change === 'capability' ? 'RUN_PAGE_UNAVAILABLE' : 'RUN_PAGE_CHANGED');
  }
});

test('navigation cancels a retained request and concurrent reads share existing page limits', async (t) => {
  const { artifact, context, owner, request, invoke } = setup(t);
  const pending = [];
  context.respond = (input) => input.operation === 'getRun' ? Promise.resolve({ status: 200, body: context.state.snapshot })
    : new Promise((resolve) => pending.push(resolve));
  const first = invoke(request);
  assert.equal((await invoke(request)).code, 'RUN_PAGE_BUSY');
  owner.resetRenderer();
  assert.equal(context.calls[0].options.signal.aborted, true);
  pending[0]({ status: 200, body: { items: [artifact], next_cursor: null } });
  assert.equal((await first).code, 'RUN_PAGE_INTERRUPTED');
});

test('failed first-page refresh retires the previous cursor and repeated next cursor cannot advance', async (t) => {
  const { artifact, context, request, invoke } = setup(t);
  await invoke(request);
  context.respond = async (input) => ({ status: 200, body: input.operation === 'getRun' ? context.state.snapshot
    : { items: [artifact], next_cursor: 'private_cursor' } });
  assert.equal((await invoke({ ...request, direction: 'next' })).code, 'RUN_PAGE_FAILED');
  context.respond = async () => { throw new Error('private transport failure'); };
  assert.deepEqual(await invoke(request), { ok: false, code: 'RUN_PAGE_FAILED' });
  assert.equal((await invoke({ ...request, direction: 'next' })).code, 'RUN_PAGE_CHANGED');
});

test('the existing renderer model keeps one artifact page and drops a cancelled late result', async () => {
  const pending = [];
  const binding = { runId: 'run_demo', version: 1, sequence: 0, collection: 'artifacts' };
  const model = new RunPageModel({ readRunPage: (request) => new Promise((resolve) => pending.push({ request, resolve })) }, binding);
  const first = model.load('first');
  model.cancel();
  pending[0].resolve({ ok: true, value: { ...binding, page: 0, hasMore: false, items: [] } });
  await first;
  assert.equal(model.snapshot().value, null);
});

test('artifact consumption uses the authenticated frozen route and original getRun recheck over HTTP', async (t) => {
  const { artifact, context, request } = setup(t);
  const seen = [];
  const server = createServer((incoming, response) => {
    seen.push([incoming.method, incoming.url, incoming.headers.authorization]);
    response.setHeader('Content-Type', 'application/json');
    response.end(JSON.stringify(incoming.url.includes('/artifacts') ? { items: [artifact], next_cursor: null } : context.state.snapshot));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const transport = new BackendHttpTransport({ host: '127.0.0.1', port: server.address().port, token: 'f'.repeat(64) }, codec);
  const handlers = new Map();
  const owner = new RunPageIpc({ handle: (key, handler) => handlers.set(key, handler), removeHandler: (key) => handlers.delete(key) },
    () => true, () => context.state, () => transport);
  owner.bind(transport);
  try {
    const result = await handlers.get('backend:read-run-page')({}, request);
    assert.equal(result.value.items[0].content_hash, artifact.content_hash);
    assert.deepEqual(seen, [['GET', `/api/v2/runs/${request.runId}/artifacts?limit=50`, `Bearer ${'f'.repeat(64)}`],
      ['GET', `/api/v2/runs/${request.runId}`, `Bearer ${'f'.repeat(64)}`]]);
  } finally { owner.close(); transport.disconnect(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); }
});
