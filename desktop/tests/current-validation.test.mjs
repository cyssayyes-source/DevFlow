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
  const record = { id: 'validation_original', run_id: state.selection.runId, call_id: null, observed_result: 'passed',
    scope_hash: 'a'.repeat(64), environment_hash: 'b'.repeat(64), recorded_at: '2026-12-05T00:00:00Z', result_ref: 'private_evidence' };
  const current = { run_id: state.selection.runId, current_validation_status: 'passed', as_of: '2026-12-07T00:00:00Z',
    scope_hash: record.scope_hash, environment_hash: record.environment_hash, reasons: [], records: [record], next_cursor: 'main_cursor' };
  const context = { state, sender: {}, enabled: true, calls: [], respond: undefined };
  context.respond = async (request) => ({ status: 200, body: request.operation === 'getRun' ? context.state.snapshot : current });
  const transport = { request: async (request, options) => { context.calls.push({ request, options }); return context.respond(request, options); } };
  const handlers = new Map();
  const owner = new RunPageIpc({ handle: (key, handler) => handlers.set(key, handler), removeHandler: (key) => handlers.delete(key) },
    (event) => event === context.sender, () => context.state, () => transport, () => context.enabled ? transport : undefined);
  owner.bind(transport);
  t.after(() => owner.close());
  const request = { runId: state.selection.runId, version: state.snapshot.run.version, sequence: state.snapshot.run.last_event_seq,
    collection: 'currentValidation', direction: 'first', page: 0 };
  return { record, current, context, owner, request, handlers, invoke: (...args) => handlers.get('backend:read-run-page')(context.sender, ...args) };
}

test('current validation requires its own capability, trusted sender and bounded fixed input', async (t) => {
  const { context, request, handlers, invoke } = setup(t);
  context.enabled = false;
  assert.deepEqual(await invoke(request), { ok: false, code: 'RUN_PAGE_UNAVAILABLE' });
  context.enabled = true;
  assert.equal((await handlers.get('backend:read-run-page')({}, request)).code, 'RUN_PAGE_INVALID');
  for (const extra of [{ cursor: 'renderer_cursor' }, { limit: 1000 }, { operation: 'getRun' }, { as_of: 'now' },
    { scope_hash: 'a'.repeat(64) }, { version: 0 }, { direction: 'first', page: 1 }]) {
    assert.equal((await invoke({ ...request, ...extra })).code, 'RUN_PAGE_INVALID');
  }
  context.state = { ...context.state, stale: true };
  assert.equal((await invoke(request)).code, 'RUN_PAGE_CHANGED');
  assert.equal(context.calls.length, 0);
});

test('each page carries its own applicability and records without mutating historical status', async (t) => {
  const { current, context, request, invoke } = setup(t);
  const original = structuredClone(context.state.snapshot);
  assert.equal((await invoke({ ...request, direction: 'next' })).code, 'RUN_PAGE_CHANGED');
  const first = await invoke(request);
  assert.equal(first.value.applicability.current_validation_status, 'passed');
  assert.equal(first.value.items[0].id, 'validation_original');
  assert.ok(!JSON.stringify(first).includes('main_cursor'));
  assert.ok(!('records' in first.value.applicability));
  const second = { ...current, current_validation_status: 'inconclusive', as_of: '2026-12-07T00:00:01Z',
    scope_hash: 'c'.repeat(64), environment_hash: null, reasons: ['Scope changed'], records: [], next_cursor: null };
  context.respond = async (input) => ({ status: 200, body: input.operation === 'getRun' ? context.state.snapshot : second });
  const next = await invoke({ ...request, direction: 'next' });
  assert.deepEqual(next.value.applicability, { run_id: second.run_id, current_validation_status: 'inconclusive',
    as_of: second.as_of, scope_hash: second.scope_hash, environment_hash: null, reasons: ['Scope changed'] });
  assert.deepEqual(next.value.items, []);
  assert.equal(next.value.page, 1);
  assert.equal(next.value.hasMore, false);
  assert.equal((await invoke({ ...request, direction: 'next' })).code, 'RUN_PAGE_CHANGED');
  assert.equal((await invoke({ ...request, direction: 'next', page: 1 })).code, 'RUN_PAGE_END');
  assert.deepEqual(context.state.snapshot, original);
  assert.deepEqual(context.calls.map(({ request: input }) => input), [
    { operation: 'getCurrentValidation', id: request.runId, query: { limit: 50 } }, { operation: 'getRun', id: request.runId },
    { operation: 'getCurrentValidation', id: request.runId, query: { limit: 50, cursor: 'main_cursor' } }, { operation: 'getRun', id: request.runId },
  ]);
});

test('malformed, foreign, duplicate and oversized current validation responses are rejected', async (t) => {
  const { record, current, context, request, invoke } = setup(t);
  for (const body of [{ ...current, run_id: 'foreign' }, { ...current, records: [{ ...record, run_id: 'foreign' }] },
    { ...current, records: [record, record] }, { ...current, current_validation_status: 'succeeded' },
    { ...current, as_of: 'yesterday' }, { ...current, records: [] }, { ...current, scope_hash: null },
    { ...current, environment_hash: 'bad' }, { ...current, reasons: Array(33).fill('reason') },
    { ...current, path: 'C:/private' }, { ...current, records: Array.from({ length: 51 }, (_, i) => ({ ...record, id: `v_${i}` })) }]) {
    context.respond = async () => ({ status: 200, body });
    assert.deepEqual(await invoke(request), { ok: false, code: 'RUN_PAGE_FAILED' });
  }
  assert.ok(context.calls.every(({ request: input }) => input.operation === 'getCurrentValidation'));
});

test('all frozen statuses remain distinct and no extra relationship with historical records is invented', async (t) => {
  const { current, context, request, invoke } = setup(t);
  for (const status of ['passed', 'failed', 'not_run', 'inconclusive']) {
    const body = { ...current, current_validation_status: status, next_cursor: null };
    context.respond = async (input) => ({ status: 200, body: input.operation === 'getRun' ? context.state.snapshot : body });
    const result = await invoke(request);
    assert.equal(result.value.applicability.current_validation_status, status);
    assert.equal(result.value.items[0].observed_result, 'passed');
  }
});

test('Run updates, observer replacement, capability withdrawal and navigation suppress late responses', async (t) => {
  const { current, context, owner, request, invoke } = setup(t);
  const original = context.state;
  for (const change of ['server', 'owner', 'capability', 'renderer']) {
    context.enabled = true;
    context.state = original;
    context.respond = async (input) => {
      if (input.operation === 'getCurrentValidation') return { status: 200, body: current };
      if (change === 'owner') context.state = { ...original, selection: { ...original.selection } };
      if (change === 'capability') context.enabled = false;
      if (change === 'renderer') owner.resetRenderer();
      return { status: 200, body: change === 'server'
        ? { ...original.snapshot, run: { ...original.snapshot.run, last_event_seq: request.sequence + 1 } } : original.snapshot };
    };
    assert.equal((await invoke(request)).code, change === 'capability' ? 'RUN_PAGE_UNAVAILABLE'
      : change === 'renderer' ? 'RUN_PAGE_INTERRUPTED' : 'RUN_PAGE_CHANGED');
  }
});

test('first refresh failure retires the old cursor; repeated cursor cannot advance', async (t) => {
  const { context, request, invoke } = setup(t);
  await invoke(request);
  assert.equal((await invoke({ ...request, direction: 'next' })).code, 'RUN_PAGE_FAILED');
  context.respond = async () => { throw new Error('private source details'); };
  assert.deepEqual(await invoke(request), { ok: false, code: 'RUN_PAGE_FAILED' });
  assert.equal((await invoke({ ...request, direction: 'next' })).code, 'RUN_PAGE_CHANGED');
});

test('validation shares the two-request cap and retains cancelled requests until they settle', async (t) => {
  const { current, context, owner, request, invoke } = setup(t);
  const pending = [];
  context.respond = (input) => input.operation === 'getRun' ? Promise.resolve({ status: 200, body: context.state.snapshot })
    : new Promise((resolve) => pending.push(resolve));
  const first = invoke(request);
  assert.equal((await invoke(request)).code, 'RUN_PAGE_BUSY');
  const artifacts = invoke({ ...request, collection: 'artifacts' });
  assert.equal((await invoke({ ...request, collection: 'tools' })).code, 'RUN_PAGE_BUSY');
  owner.resetRenderer();
  assert.ok(context.calls.every(({ options }) => options.signal.aborted));
  assert.equal((await invoke(request)).code, 'RUN_PAGE_BUSY');
  pending[0]({ status: 200, body: current });
  pending[1]({ status: 200, body: { items: [], next_cursor: null } });
  assert.equal((await first).code, 'RUN_PAGE_INTERRUPTED');
  assert.equal((await artifacts).code, 'RUN_PAGE_INTERRUPTED');
});

test('renderer replaces page metadata and clears old applicability on failed reads or cancellation', async (t) => {
  const { current, request, invoke } = setup(t);
  const firstPage = (await invoke(request)).value;
  const calls = [];
  let fail = false;
  let reject = false;
  const bridge = { readRunPage: async (input) => {
    calls.push(input);
    if (reject) throw new Error('transport');
    if (fail) return { ok: false, code: 'RUN_PAGE_FAILED' };
    return { ok: true, value: input.direction === 'first' ? firstPage : { ...firstPage, page: input.page + 1, hasMore: false,
      items: [], applicability: { ...firstPage.applicability, current_validation_status: 'inconclusive', as_of: '2026-12-07T00:00:01Z' } } };
  } };
  const { direction, page, ...binding } = request;
  const model = new RunPageModel(bridge, binding);
  await model.load('first');
  await model.load('next');
  assert.equal(model.snapshot().value.items.length, 0);
  assert.notEqual(model.snapshot().value.applicability.as_of, current.as_of);
  fail = true;
  await model.load('first');
  assert.equal(model.snapshot().value, null);
  fail = false;
  await model.load('next');
  assert.deepEqual(calls.slice(-2).map((input) => input.direction), ['first', 'next']);
  reject = true;
  await model.load('next');
  assert.equal(model.snapshot().value, null);
  let finish;
  const delayed = new RunPageModel({ readRunPage: () => new Promise((resolve) => { finish = resolve; }) }, binding);
  const reading = delayed.load('first');
  delayed.cancel();
  finish({ ok: true, value: firstPage });
  await reading;
  assert.equal(delayed.snapshot().value, null);
});

test('actual authenticated frozen HTTP routes validate CurrentValidation and recheck the original Run', async (t) => {
  const { current, context, request } = setup(t);
  const seen = [];
  const server = createServer((incoming, response) => {
    seen.push([incoming.method, incoming.url, incoming.headers.authorization]);
    response.setHeader('Content-Type', 'application/json');
    response.end(JSON.stringify(incoming.url.includes('/validation') ? current : context.state.snapshot));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const transport = new BackendHttpTransport({ host: '127.0.0.1', port: server.address().port, token: 'f'.repeat(64) }, codec);
  const handlers = new Map();
  const owner = new RunPageIpc({ handle: (key, handler) => handlers.set(key, handler), removeHandler: (key) => handlers.delete(key) },
    () => true, () => context.state, undefined, () => transport);
  owner.bind(transport);
  try {
    const result = await handlers.get('backend:read-run-page')({}, request);
    assert.equal(result.value.applicability.as_of, current.as_of);
    assert.deepEqual(seen, [['GET', `/api/v2/runs/${request.runId}/validation?limit=50`, `Bearer ${'f'.repeat(64)}`],
      ['GET', `/api/v2/runs/${request.runId}`, `Bearer ${'f'.repeat(64)}`]]);
  } finally { owner.close(); transport.disconnect(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); }
});
