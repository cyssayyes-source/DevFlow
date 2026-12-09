import assert from 'node:assert/strict';
import { test } from 'node:test';
import { WorkspaceValidationIpc } from '../dist/electron/main/backend/workspaceValidationIpc.js';
import { WorkspaceValidationError } from '../dist/electron/main/backend/workspaceValidationCodec.js';

const request = { workspaceId: 'workspace_one', expectedVersion: null, requestId: 'save_one', scopes: [] };
function setup(connection) {
  const handlers = new Map(); let current = connection;
  const ipc = { handle: (name, handler) => handlers.set(name, handler), removeHandler: (name) => handlers.delete(name) };
  const valid = {};
  const broker = new WorkspaceValidationIpc(ipc, (event) => event === valid, () => current);
  return { handlers, broker, invoke: (name, value) => handlers.get(name)(valid, value), switch: (value) => { current = value; } };
}

test('untrusted senders and execution-shaped settings never reach original connection', async () => {
  let calls = 0;
  const setupValue = setup({ configure: async () => { calls++; }, get: async () => { calls++; } });
  assert.equal((await setupValue.handlers.get('workspace-validation:get')({}, 'workspace_one')).ok, false);
  assert.equal((await setupValue.invoke('workspace-validation:save', { ...request, approval: true })).ok, false);
  assert.equal((await setupValue.invoke('workspace-validation:get', '../workspace')).ok, false);
  assert.equal(calls, 0); setupValue.broker.close(); assert.equal(setupValue.handlers.size, 0);
});

test('settings failure remains uncertain and same explicit request can be resolved without changing idempotency', async () => {
  const seen = [];
  const subject = setup({ configure: async (value) => {
    seen.push(value); if (seen.length === 1) throw new WorkspaceValidationError('VALIDATION_TIMEOUT');
    return { record: { workspace_id: value.workspaceId, version: 1, scopes: value.scopes } };
  } });
  assert.deepEqual(await subject.invoke('workspace-validation:save', request), { ok: false, code: 'VALIDATION_TIMEOUT', uncertain: true });
  assert.equal((await subject.invoke('workspace-validation:save', request)).ok, true);
  assert.deepEqual(seen, [request, request]); subject.broker.close();
});

test('renderer reset aborts original operation and stale completion cannot become a successful save', async () => {
  let release, signal;
  const gate = new Promise((resolve) => { release = resolve; });
  const subject = setup({ configure: async (_request, value) => { signal = value; await gate; return { record: null }; } });
  const pending = subject.invoke('workspace-validation:save', request);
  await new Promise((resolve) => setImmediate(resolve)); subject.broker.resetRenderer();
  assert.equal(signal.aborted, true); release();
  assert.deepEqual(await pending, { ok: false, code: 'VALIDATION_CANCELLED', uncertain: true }); subject.broker.close();
});
