import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ManagedExit } from '../dist/electron/main/backend/managedExit.js';

function fixture() {
  const events = [];
  const state = { phase: 'ready', health: 'healthy', capabilities: ['desktop.lifecycle', 'desktop.owner_watch'],
    code: null, backendExit: null, shutdown: null };
  const backend = { state, cancelAndExit: async () => { events.push('stop'); return true; } };
  const dialogs = { confirm: async () => { events.push('confirm'); return true; }, retry: async () => { events.push('retry'); return false; },
    acknowledgeCrash: async () => { events.push('crash'); return true; }, progress: (waiting) => { events.push(waiting ? 'waiting' : 'idle'); } };
  return { backend, dialogs, events, exit: new ManagedExit(backend, dialogs) };
}
const crash = { observation: 'original_process_exited', instanceId: 'instance_one', code: 1, signal: null, runtimeSafety: 'unverified' };

test('native return leaves backend and task state untouched', async () => {
  const context = fixture();
  context.dialogs.confirm = async () => false;
  const before = structuredClone(context.backend.state);
  assert.equal(await context.exit.request(), false);
  assert.deepEqual(context.backend.state, before);
  assert.deepEqual(context.events, ['idle']);
});

test('repeated window-close and before-quit requests share one explicit confirmation', async () => {
  const context = fixture();
  let complete;
  context.backend.cancelAndExit = () => new Promise((resolve) => { complete = resolve; });
  const first = context.exit.request();
  assert.equal(first, context.exit.request());
  await new Promise((resolve) => setImmediate(resolve));
  complete(true);
  assert.equal(await first, true);
  assert.equal(await context.exit.request(), true);
  assert.deepEqual(context.events, ['confirm', 'waiting', 'idle']);
});

test('incomplete drainage preserves evidence and returns without declaring exit', async () => {
  const context = fixture();
  context.backend.state.shutdown = { activeRuns: 2, pendingDrain: ['processes_stopped', 'business_flushed'] };
  context.backend.cancelAndExit = async () => false;
  assert.equal(await context.exit.request(), false);
  assert.deepEqual(context.events, ['confirm', 'waiting', 'retry', 'idle']);
  assert.equal(context.backend.state.shutdown.activeRuns, 2);
});

test('explicit retries use the same backend owner and only its true result permits normal exit', async () => {
  const context = fixture();
  let attempts = 0;
  context.backend.cancelAndExit = async () => ++attempts === 2;
  context.dialogs.retry = async () => true;
  assert.equal(await context.exit.request(), true);
  assert.equal(attempts, 2);
});

test('HTTP failure without an original process exit never takes the crash-exit path', async () => {
  const context = fixture();
  Object.assign(context.backend.state, { phase: 'failed', code: 'LIFECYCLE_TIMEOUT' });
  context.backend.cancelAndExit = async () => false;
  assert.equal(await context.exit.request(), false);
  assert.ok(!context.events.includes('crash'));
});

test('verified original process crash requires explicit acknowledgement and never writes safe task facts', async () => {
  const context = fixture();
  Object.assign(context.backend.state, { phase: 'failed', code: 'BACKEND_EXIT_UNVERIFIED', backendExit: crash });
  const before = structuredClone(context.backend.state);
  assert.equal(await context.exit.request(), true);
  assert.deepEqual(context.events, ['crash', 'idle']);
  assert.deepEqual(context.backend.state, before);
});

test('root loss during a shutdown attempt changes to crash acknowledgement, not endless HTTP retry', async () => {
  const context = fixture();
  context.backend.cancelAndExit = async () => { context.backend.state.backendExit = crash; return false; };
  context.dialogs.acknowledgeCrash = async () => { context.events.push('crash'); return false; };
  assert.equal(await context.exit.request(), false);
  assert.deepEqual(context.events, ['confirm', 'waiting', 'crash', 'idle']);
});

test('dialog and transport exceptions never permit exit', async () => {
  for (const stage of ['confirm', 'retry', 'acknowledgeCrash']) {
    const context = fixture();
    context.backend.cancelAndExit = async () => false;
    if (stage === 'acknowledgeCrash') Object.assign(context.backend.state, { phase: 'failed', backendExit: crash });
    context.dialogs[stage] = async () => { throw new Error('dialog gone'); };
    assert.equal(await context.exit.request(), false);
  }
});

test('missing installation still passes through backend cleanup but requires no task cancellation confirmation', async () => {
  const context = fixture();
  context.backend.state.code = 'BACKEND_NOT_INSTALLED';
  assert.equal(await context.exit.request(), true);
  assert.deepEqual(context.events, ['waiting', 'stop', 'idle']);
});
