import assert from 'node:assert/strict';
import test from 'node:test';
import { NativeGenerationBroker } from '../dist/electron/main/backend/generationBroker.js';
import { prepared, prepareRequest, status, run } from './generation-fixtures.mjs';

const fakeSecret = 'FAKE_send_start_secret';
function deferred() { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; }
function fixture(t, options = {}) {
  const summary = prepared(), calls = [];
  const state = { context: { workspaceId: summary.workspace_id, sessionId: summary.session_id,
    canonicalRoot: summary.canonical_root, confirmationScope: summary.intent.confirmation_scope },
    ready: true, now: Date.parse('2026-12-07T00:01:00Z'), credential: () => fakeSecret, observed: status() };
  const client = { instanceId: summary.instance_id,
    async prepare() { calls.push('prepare'); return structuredClone(summary); },
    async resolve() { calls.push('resolve'); return structuredClone(state.observed); },
    async confirm(request) {
      calls.push('confirm'); assert.equal(request.secret, fakeSecret);
      state.observed = { ...state.observed, state: 'consumed', run: run(), confirmable: false, authorization: 'active',
        credential_state: 'installed', confirmation_id: request.confirmation_id, worker_state: 'finished', execution: 'started' };
      return structuredClone(state.observed);
    },
    async revoke() { throw new Error('unused'); },
  };
  const broker = new NativeGenerationBroker(client, { credentialBindings: [{ provider: summary.provider_binding, credentialEnv: 'TEST_KEY' }],
    context: () => state.context,
    readiness: async () => { calls.push('readiness'); return { instance_id: summary.instance_id, compatible: true,
      health: state.ready ? 'healthy' : 'faulted', phase: 'ready', admission_open: state.ready }; },
    observeRun: async () => { throw new Error('unused'); },
    readCredential: () => { calls.push('credential'); return state.credential(); },
    now: () => state.now, ...options });
  t.after(() => broker.close());
  return { broker, client, summary, state, calls };
}

test('Send starts the exact retained intent once without consulting the legacy native dialog', async (t) => {
  const f = fixture(t, { showMessageBox: () => { assert.fail('Send must not open a dialog'); } });
  const item = await f.broker.prepare(prepareRequest());
  const result = await f.broker.start(item.handle);
  assert.equal(result.outcome, 'observed'); assert.equal(result.status.execution, 'started');
  assert.equal(JSON.stringify(result).includes(fakeSecret), false);
  await assert.rejects(f.broker.start(item.handle), { code: 'GENERATION_RESOLVE_ONLY' });
  assert.equal((await f.broker.resolve(item.handle)).run.id, 'run_one');
  assert.equal(f.calls.filter((name) => name === 'credential').length, 1);
  assert.equal(f.calls.filter((name) => name === 'confirm').length, 1);
});

test('production composition needs no native callback and legacy confirm is refused before secrets', async (t) => {
  const f = fixture(t); const { handle } = await f.broker.prepare(prepareRequest());
  await assert.rejects(f.broker.confirm(handle), { code: 'GENERATION_SEND_REQUIRED' });
  assert.equal(f.calls.includes('credential'), false);
  assert.equal((await f.broker.start(handle)).outcome, 'observed');
});

test('wrong selection, lost readiness, expiry and replaced bindings refuse before credential access', async (t) => {
  for (const change of ['selection', 'readiness', 'expiry', 'binding']) {
    const f = fixture(t);
    if (change === 'binding') f.summary.provider_binding.endpoint = 'https://different.example/v1';
    if (change === 'binding') {
      await assert.rejects(f.broker.prepare(prepareRequest()), { code: 'GENERATION_CONFIG_UNTRUSTED' });
    } else {
      const { handle } = await f.broker.prepare(prepareRequest());
      if (change === 'selection') f.state.context = { ...f.state.context, sessionId: 'other_session' };
      else if (change === 'readiness') f.state.ready = false;
      else f.state.now = Date.parse(f.summary.expires_at);
      await assert.rejects(f.broker.start(handle), { code: change === 'selection' ? 'GENERATION_SELECTION_CHANGED'
        : change === 'readiness' ? 'GENERATION_NOT_READY' : 'GENERATION_INTENT_EXPIRED' });
    }
    assert.equal(f.calls.some((name) => ['credential', 'confirm'].includes(name)), false);
  }
});

test('lost confirm response permits only original secretless resolution even if server reports not received', async (t) => {
  const f = fixture(t);
  f.client.confirm = async () => { f.calls.push('confirm'); throw new Error(fakeSecret); };
  const { handle } = await f.broker.prepare(prepareRequest());
  assert.deepEqual(await f.broker.start(handle), { outcome: 'unknown', code: 'GENERATION_RESOLVE_REQUIRED' });
  assert.equal((await f.broker.resolve(handle)).confirmable, true);
  await assert.rejects(f.broker.start(handle), { code: 'GENERATION_RESOLVE_ONLY' });
  assert.equal(f.calls.filter((name) => name === 'credential').length, 1);
  assert.equal(f.calls.filter((name) => name === 'confirm').length, 1);
});

test('asynchronous credentials remain one-shot and recheck document, health, expiry and close before upload', async (t) => {
  for (const change of ['selection', 'invalidation', 'readiness', 'expiry', 'close']) {
    const f = fixture(t), entered = deferred(), secret = deferred();
    f.state.credential = async () => { entered.resolve(); return secret.promise; };
    const { handle } = await f.broker.prepare(prepareRequest());
    const pending = f.broker.start(handle); await entered.promise;
    await assert.rejects(f.broker.start(handle), { code: 'GENERATION_RESOLVE_ONLY' });
    if (change === 'selection') f.state.context = { ...f.state.context, sessionId: 'other_session' };
    else if (change === 'invalidation') f.broker.invalidate();
    else if (change === 'readiness') f.state.ready = false;
    else if (change === 'expiry') f.state.now = Date.parse(f.summary.expires_at);
    else f.broker.close();
    secret.resolve(fakeSecret);
    assert.deepEqual(await pending, { outcome: 'not_sent', code: 'GENERATION_CONFIRMATION_NOT_SENT' });
    assert.equal(f.calls.filter((name) => name === 'credential').length, 1);
    assert.equal(f.calls.includes('confirm'), false);
  }
});

test('credential reader failures stay redacted and never allow another read', async (t) => {
  const f = fixture(t);
  f.state.credential = async () => { throw new Error(fakeSecret); };
  const { handle } = await f.broker.prepare(prepareRequest());
  const result = await f.broker.start(handle);
  assert.deepEqual(result, { outcome: 'not_sent', code: 'GENERATION_CONFIRMATION_NOT_SENT' });
  assert.equal(JSON.stringify(result).includes(fakeSecret), false);
  await assert.rejects(f.broker.start(handle), { code: 'GENERATION_RESOLVE_ONLY' });
  assert.equal(f.calls.filter((name) => name === 'credential').length, 1);
});
