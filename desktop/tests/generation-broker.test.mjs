import assert from 'node:assert/strict';
import { test } from 'node:test';
import { NativeGenerationBroker, generationConfirmationOptions } from '../dist/electron/main/backend/generationBroker.js';
import { GenerationHttpError } from '../dist/electron/main/backend/generationClient.js';
import { prepared, prepareRequest, status, run } from './generation-fixtures.mjs';

const FAKE_SECRET = 'FAKE_native_generation_credential';
const ready = { protocol_version: 1, instance_id: 'desktop_instance', phase: 'ready', health: 'healthy',
  health_revision: 1, compatible: true, admission_open: true, reason_code: null };

function deferred() { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; }
function continuousDetail(detail) { return detail.replace(/\n {2}/g, ''); }
function fixture(overrides = {}) {
  const summary = prepared();
  let context = { workspaceId: summary.workspace_id, sessionId: summary.session_id, canonicalRoot: summary.canonical_root,
    rootIdentity: summary.root_identity, confirmationScope: summary.intent.confirmation_scope };
  let observed = status();
  const calls = [];
  const client = {
    instanceId: 'desktop_instance',
    async prepare(request) { calls.push({ operation: 'prepare', request }); return structuredClone(summary); },
    async resolve(request) { calls.push({ operation: 'resolve', request }); return structuredClone(observed); },
    async confirm(request) {
      calls.push({ operation: 'confirm', request: { ...request, secret: '<redacted>' }, actualSecret: request.secret });
      observed = { ...status(), state: 'consumed', run: run(), confirmable: false, confirmation_id: request.confirmation_id,
        credential_state: 'installed', authorization: 'active', worker_state: 'finished', execution: 'started', observation_id: 2 };
      return structuredClone(observed);
    },
    async revoke(request) {
      calls.push({ operation: 'revoke', request: structuredClone(request) });
      observed = { ...observed, authorization: 'revoked', confirmable: false, observation_id: observed.observation_id + 1,
        state: observed.run ? 'consumed' : 'revoked' };
      return structuredClone(observed);
    },
  };
  const options = { credentialBindings: [{ provider: structuredClone(summary.provider_binding), credentialEnv: 'TEST_GENERATION_KEY' }],
    context: () => context, readiness: async () => { calls.push({ operation: 'readiness' }); return ready; },
    observeRun: async (id) => {
      calls.push({ operation: 'observeRun', id });
      const zeroUsage = { model_attempts: 0, tokens: 0, graph_steps: 0, active_seconds: 0 };
      return { run: { ...run(), version: 9 }, question: null, approval: null,
        inputs: { items: [], next_after_input_seq: null, received_input_seq: 1, applied_input_seq: 0, context_revision: 0 },
        messages: { items: [], next_cursor: null }, tools: [], changes: [], validation_records: [],
        budget: { version: 1, limits: summary.request.budget, consumed: zeroUsage, reserved: zeroUsage,
          deadline_at: '2026-12-07T00:10:00Z', measurement_quality: 'measured' },
        next_tools_cursor: null, next_changes_cursor: null, next_validation_cursor: null };
    },
    showMessageBox: async (value) => { calls.push({ operation: 'dialog', value }); return { response: 1 }; },
    readCredential: (name) => { calls.push({ operation: 'credential', name }); return FAKE_SECRET; },
    now: () => Date.parse('2026-12-07T00:01:00Z'), ...overrides };
  const broker = new NativeGenerationBroker(client, options);
  return { broker, client, calls, options, summary, setContext: (value) => { context = value; }, get context() { return context; },
    setStatus: (value) => { observed = value; }, get observed() { return observed; } };
}

test('native confirmation shows exact root/model/seven budgets before one environment read and one upload', async () => {
  const f = fixture();
  const result = await f.broker.prepare(prepareRequest());
  assert.equal(Object.isFrozen(result.summary.request.budget), true);
  assert.equal(f.calls.some((call) => call.operation === 'credential'), false);
  const response = await f.broker.confirm(result.handle);
  assert.equal(response.outcome, 'observed');
  assert.equal(response.status.run.status, 'queued');
  assert.equal(response.status.execution, 'started');
  const dialog = f.calls.find((call) => call.operation === 'dialog').value;
  assert.deepEqual(dialog.buttons, ['Cancel', 'Authorize Run']);
  assert.equal(dialog.defaultId, 0);
  assert.equal(dialog.cancelId, 0);
  for (const text of [JSON.stringify(result.summary.canonical_root), 'model_one', 'https://provider.example/v1',
    'Model attempts: 10', 'Attempts per step: 2', 'Total tokens: 5000', 'Output tokens per attempt: 500',
    'Active seconds: 60', 'Deadline seconds: 600', 'Graph steps: 100', 'message_one @ 2', 'TEST_GENERATION_KEY',
    result.summary.intent.sha256]) assert.ok(continuousDetail(dialog.detail).includes(text), text);
  assert.equal(dialog.detail.includes(FAKE_SECRET), false);
  const operations = f.calls.map((call) => call.operation);
  assert.ok(operations.indexOf('dialog') < operations.indexOf('credential'));
  assert.ok(operations.indexOf('credential') < operations.indexOf('confirm'));
  const confirmation = f.calls.find((call) => call.operation === 'confirm');
  assert.equal(confirmation.actualSecret, FAKE_SECRET);
  assert.deepEqual(Object.keys(confirmation.request).sort(), ['instance_id', 'intent', 'confirmation_id', 'secret'].sort());
  assert.equal(JSON.stringify(response).includes(FAKE_SECRET), false);
  await assert.rejects(f.broker.confirm(result.handle), { code: 'GENERATION_RESOLVE_ONLY' });
  const resolved = await f.broker.resolve(result.handle);
  assert.equal(resolved.run.id, 'run_one');
  assert.equal(f.calls.filter((call) => call.operation === 'credential').length, 1);
  assert.equal(f.calls.filter((call) => call.operation === 'confirm').length, 1);
});

test('reply loss followed by not_received/confirmable status never reads or uploads credentials again', async () => {
  const f = fixture();
  f.client.confirm = async () => { f.calls.push({ operation: 'confirm' }); throw new Error(FAKE_SECRET); };
  const { handle } = await f.broker.prepare(prepareRequest());
  assert.deepEqual(await f.broker.confirm(handle), { outcome: 'unknown', code: 'GENERATION_RESOLVE_REQUIRED' });
  assert.equal((await f.broker.resolve(handle)).confirmable, true);
  const replay = await f.broker.prepare(prepareRequest());
  assert.equal(replay.handle, handle);
  await assert.rejects(f.broker.confirm(handle), { code: 'GENERATION_RESOLVE_ONLY' });
  assert.equal(f.calls.filter((call) => call.operation === 'credential').length, 1);
  assert.equal(f.calls.filter((call) => call.operation === 'confirm').length, 1);
});

test('cancelled native dialog does not read environment or submit confirmation', async () => {
  const f = fixture({ showMessageBox: async () => ({ response: 0 }) });
  const { handle } = await f.broker.prepare(prepareRequest());
  assert.deepEqual(await f.broker.confirm(handle), { outcome: 'cancelled' });
  assert.equal(f.calls.some((call) => ['credential', 'confirm'].includes(call.operation)), false);
});

test('navigation and invalidation during a native prompt reject a late approval including A-B-A', async () => {
  for (const change of ['context', 'invalidation', 'close']) {
    const prompt = deferred(), entered = deferred();
    const f = fixture({ showMessageBox: async () => { entered.resolve(); return prompt.promise; } });
    const { handle } = await f.broker.prepare(prepareRequest());
    const pending = f.broker.confirm(handle);
    await entered.promise;
    if (change === 'context') f.setContext({ ...f.context, sessionId: 'different_session' });
    else if (change === 'close') f.broker.close();
    else f.broker.invalidate();
    prompt.resolve({ response: 1 });
    await assert.rejects(pending, { code: change === 'close' ? 'GENERATION_CLOSED' : 'GENERATION_SELECTION_CHANGED' });
    assert.equal(f.calls.some((call) => ['credential', 'confirm'].includes(call.operation)), false);
  }
});

test('only one prompt can be open; renderer-style confirmation bodies cannot replace opaque handles', async () => {
  const prompt = deferred(), entered = deferred();
  const f = fixture({ showMessageBox: async () => { entered.resolve(); return prompt.promise; } });
  const { handle } = await f.broker.prepare(prepareRequest());
  const first = f.broker.confirm(handle);
  await entered.promise;
  await assert.rejects(f.broker.confirm(handle), { code: 'GENERATION_CONFIRMATION_PENDING' });
  await assert.rejects(f.broker.confirm({ intent: f.summary.intent, secret: FAKE_SECRET }), { code: 'GENERATION_HANDLE_INVALID' });
  prompt.resolve({ response: 0 });
  await first;
  assert.equal(f.calls.some((call) => call.operation === 'credential'), false);
});

test('untrusted endpoint/config/version/ref and mismatched workspace or source summary never prompt', async () => {
  const changes = [
    (s) => { s.provider_binding.endpoint = 'https://changed.example/v1'; },
    (s) => { s.provider_binding.config_version = 2; s.model_profile.config_version = 2; },
    (s) => { s.provider_binding.credential_ref = 'other_ref'; },
    (s) => { s.canonical_root = 'D:\\other'; },
    (s) => { s.root_identity = 'other_identity'; },
    (s) => { s.workspace_id = 'other_workspace'; },
    (s) => { s.request.budget.max_total_tokens += 1; },
    (s) => { s.request.source_message_ids = []; s.sources = []; },
  ];
  for (const mutate of changes) {
    const f = fixture();
    mutate(f.summary);
    await assert.rejects(f.broker.prepare(prepareRequest()));
    assert.equal(f.calls.some((call) => ['dialog', 'credential', 'confirm'].includes(call.operation)), false);
  }
});

test('trusted env mapping is copied and only the exact confirmed name is read', async () => {
  const f = fixture();
  f.options.credentialBindings[0].credentialEnv = 'OTHER_ENV';
  f.options.credentialBindings[0].provider.endpoint = 'https://other.example';
  const { handle } = await f.broker.prepare(prepareRequest());
  await f.broker.confirm(handle);
  assert.deepEqual(f.calls.filter((call) => call.operation === 'credential').map((call) => call.name), ['TEST_GENERATION_KEY']);
  for (const name of ['', 'PATH=bad', 'bad-name', 'x\n', 'a'.repeat(257)]) {
    assert.throws(() => fixture({ credentialBindings: [{ provider: prepared().provider_binding, credentialEnv: name }] }),
      { code: 'GENERATION_CONFIG_INVALID' });
  }
});

test('expiry/readiness changes after approval refuse before secret access', async () => {
  for (const mode of ['expired', 'readiness']) {
    let approved = false;
    const f = fixture({ showMessageBox: async () => { approved = true; return { response: 1 }; },
      now: () => Date.parse(approved && mode === 'expired' ? '2026-12-07T00:05:00Z' : '2026-12-07T00:01:00Z'),
      readiness: async () => approved && mode === 'readiness' ? { ...ready, admission_open: false, phase: 'stopping' } : ready });
    const { handle } = await f.broker.prepare(prepareRequest());
    await assert.rejects(f.broker.confirm(handle), { code: mode === 'expired' ? 'GENERATION_INTENT_EXPIRED' : 'GENERATION_NOT_READY' });
    assert.equal(f.calls.some((call) => ['credential', 'confirm'].includes(call.operation)), false);
  }
});

test('bad/missing/throwing credential is never uploaded or echoed and consumes this local attempt', async () => {
  for (const secret of [undefined, '', 'has space', 'has\nline', '\u5bc6', 'x'.repeat(4097), new Error(FAKE_SECRET)]) {
    let reads = 0;
    const f = fixture({ readCredential: () => { reads += 1; if (secret instanceof Error) throw secret; return secret; } });
    const { handle } = await f.broker.prepare(prepareRequest());
    const result = await f.broker.confirm(handle);
    assert.deepEqual(result, { outcome: 'not_sent', code: 'GENERATION_CONFIRMATION_NOT_SENT' });
    assert.equal(JSON.stringify(result).includes(FAKE_SECRET), false);
    await assert.rejects(f.broker.confirm(handle), { code: 'GENERATION_RESOLVE_ONLY' });
    assert.equal(reads, 1);
    assert.equal(f.calls.some((call) => call.operation === 'confirm'), false);
  }
});

test('same-key prepare keeps the original request and rejects mutated immutable summary', async () => {
  const f = fixture();
  const request = prepareRequest();
  const { handle } = await f.broker.prepare(request);
  request.request.text = 'Changed request';
  await assert.rejects(f.broker.prepare(request), { code: 'GENERATION_REQUEST_CHANGED' });
  f.summary.profile_sha256 = 'f'.repeat(64);
  await assert.rejects(f.broker.prepare(prepareRequest()), { code: 'GENERATION_EVIDENCE_MISMATCH' });
  assert.equal(f.calls.some((call) => call.operation === 'credential'), false);
  assert.equal((await f.broker.resolve(handle)).state, 'prepared');
});

test('historical creation receipt is not used as consumed revoke version; unknown revoke keeps original body', async () => {
  const f = fixture();
  const { handle } = await f.broker.prepare(prepareRequest());
  await f.broker.confirm(handle);
  const original = f.client.revoke;
  let calls = 0;
  f.client.revoke = async (request) => { const result = await original(request); if (++calls === 1) throw new Error('lost reply'); return result; };
  await assert.rejects(f.broker.revoke(handle, 'native_revoke'));
  const result = await f.broker.revoke(handle, 'native_revoke');
  const requests = f.calls.filter((call) => call.operation === 'revoke').map((call) => call.request);
  assert.equal(result.run.version, 1);
  assert.equal(requests[0].expected_run_version, 9);
  assert.deepEqual(requests[0], requests[1]);
  assert.equal(f.calls.filter((call) => call.operation === 'observeRun').length, 1);
  await assert.rejects(f.broker.revoke(handle, 'replacement_key'), { code: 'GENERATION_REQUEST_CHANGED' });
});

test('unused revoke uses null and does not observe or create a Run', async () => {
  const f = fixture();
  const { handle } = await f.broker.prepare(prepareRequest());
  assert.equal((await f.broker.revoke(handle, 'withdraw')).state, 'revoked');
  assert.equal(f.calls.find((call) => call.operation === 'revoke').request.expected_run_version, null);
  assert.equal(f.calls.some((call) => ['observeRun', 'credential', 'confirm'].includes(call.operation)), false);
  await assert.rejects(f.broker.confirm(handle), { code: 'GENERATION_NOT_CONFIRMABLE' });
});

test('a definite version refusal permits a fresh explicit revoke without retrying an unknown body', async () => {
  const f = fixture();
  const { handle } = await f.broker.prepare(prepareRequest());
  await f.broker.confirm(handle);
  let calls = 0;
  f.client.revoke = async (request) => {
    f.calls.push({ operation: 'revoke', request });
    if (++calls === 1) throw new GenerationHttpError('RUN_VERSION_CONFLICT', 409);
    return { ...f.observed, authorization: 'revoked' };
  };
  await assert.rejects(f.broker.revoke(handle, 'first_revoke'), { code: 'RUN_VERSION_CONFLICT' });
  assert.equal((await f.broker.revoke(handle, 'second_revoke')).authorization, 'revoked');
  assert.equal(f.calls.filter((call) => call.operation === 'observeRun').length, 2);
  assert.deepEqual(f.calls.filter((call) => call.operation === 'revoke').map((call) => call.request.idempotency_key),
    ['first_revoke', 'second_revoke']);
});

test('invalidated prepare cannot publish a late summary even when the selection returns to its original values', async () => {
  const f = fixture();
  const pending = deferred(), entered = deferred();
  f.client.prepare = async () => { entered.resolve(); return pending.promise; };
  const operation = f.broker.prepare(prepareRequest());
  await entered.promise;
  f.broker.invalidate();
  pending.resolve(prepared());
  await assert.rejects(operation, { code: 'GENERATION_SELECTION_CHANGED' });
  assert.equal(f.calls.some((call) => call.operation === 'credential'), false);
});

test('foreign Run/status/confirmation correlation is rejected without additional upload', async () => {
  for (const field of ['session_id', 'workspace_id', 'confirmation_id', 'intent']) {
    const f = fixture();
    const { handle } = await f.broker.prepare(prepareRequest());
    await f.broker.confirm(handle);
    const changed = structuredClone(f.observed);
    if (field === 'confirmation_id') changed.confirmation_id = 'foreign_confirmation';
    else if (field === 'intent') changed.intent.sha256 = 'f'.repeat(64);
    else changed.run[field] = 'foreign';
    f.setStatus(changed);
    await assert.rejects(f.broker.resolve(handle), { code: 'GENERATION_EVIDENCE_MISMATCH' });
    assert.equal(f.calls.filter((call) => call.operation === 'confirm').length, 1);
  }
});

test('native text escapes label injection and refuses oversized summaries without truncating', () => {
  const value = prepared();
  value.canonical_root = 'D:\\original\nModel: forged\u202e';
  const prompt = generationConfirmationOptions(value, 'TEST_KEY');
  assert.ok(continuousDetail(prompt.detail).includes('\\nModel: forged\\u202e'));
  assert.equal(prompt.detail.includes('\nModel: forged'), false);
  value.request.text = 'a'.repeat(25_000);
  assert.throws(() => generationConfirmationOptions(value, 'TEST_KEY'), { code: 'GENERATION_CONFIRMATION_TOO_LARGE' });
});

test('native detail retains all digest characters and bounds every displayed line', () => {
  const value = prepared();
  value.profile_sha256 = '0123456789abcdef'.repeat(4);
  value.tool_catalog.catalog_digest = 'fedcba9876543210'.repeat(4);
  value.intent.sha256 = 'abcdef0123456789'.repeat(4);
  value.sources[0].content_hash = '6789abcdef012345'.repeat(4);
  value.model_profile.model_id = 'M'.repeat(80);
  const prompt = generationConfirmationOptions(value, 'TEST_KEY');
  const restored = continuousDetail(prompt.detail);
  for (const text of [value.profile_sha256, value.tool_catalog.catalog_digest,
    value.intent.sha256, value.sources[0].content_hash, JSON.stringify(value.model_profile.model_id)]) {
    assert.ok(restored.includes(text), text);
  }
  for (const line of prompt.detail.split('\n')) {
    const width = [...line].reduce((sum, character) => sum + (/^[\x20-\x7e]$/.test(character) ? 1 : 2), 0);
    assert.ok(width <= 48, line);
  }
  assert.ok(prompt.detail.split('\n').length <= 42);
});

test('oversized legal values and many sources refuse before prompt, credential read or upload', async () => {
  for (const change of ['request', 'sources']) {
    const f = fixture();
    const request = prepareRequest();
    if (change === 'request') {
      request.request.text = 'x'.repeat(2_000);
      f.summary.request.text = request.request.text;
    } else {
      f.summary.sources = Array.from({ length: 12 }, (_, index) => ({
        id: `message_${index}`, version: 1, content_hash: 'c'.repeat(64),
      }));
      request.request.source_message_ids = f.summary.sources.map((source) => source.id);
      f.summary.request.source_message_ids = request.request.source_message_ids;
    }
    const { handle } = await f.broker.prepare(request);
    await assert.rejects(f.broker.confirm(handle), { code: 'GENERATION_CONFIRMATION_TOO_LARGE' });
    assert.equal(f.calls.some((call) => ['dialog', 'credential', 'confirm'].includes(call.operation)), false);
  }
});
