import assert from 'node:assert/strict';
import test from 'node:test';
import { GenerationWorkspaceSelection } from '../dist/electron/main/backend/generationSelection.js';
import { NativeDesktopAgent } from '../dist/electron/main/backend/nativeDesktopAgent.js';
import { NativeGenerationBroker } from '../dist/electron/main/backend/generationBroker.js';
import { prepared, prepareRequest } from './generation-fixtures.mjs';
import { record, receipt, envelope, documents } from './profile-fixtures.mjs';

function deferred() { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; }
function fixture(t) {
  const summary = prepared(), profile = record(), calls = [];
  for (const key of ['provider_binding', 'model_profile', 'profile_id', 'profile_version', 'profile_sha256', 'capabilities', 'tool_catalog']) {
    summary[key] = structuredClone(profile[key]);
  }
  summary.thinking = profile.proposal.thinking; summary.streaming = profile.proposal.streaming;
  const workspace = { id: summary.workspace_id, name: 'Original', canonical_root: summary.canonical_root, created_at: summary.created_at };
  const session = { id: summary.session_id, workspace_id: workspace.id, title: 'Original', created_at: summary.created_at, archived_at: null, current_run: null };
  const connection = {
    listWorkspaces: async () => ({ items: [workspace], next_cursor: null }),
    request: async (request) => { assert.equal(request.operation, 'listSessions'); return { status: 200, body: { items: [session], next_cursor: null } }; },
  };
  const state = { owner: { instanceId: summary.instance_id, document: {}, connection }, transform: (value) => value,
    prepare: async (value) => value, prompts: [], reads: 0, uploads: 0 };
  let agent;
  const selection = new GenerationWorkspaceSelection(() => state.owner, () => agent?.invalidate());
  const generation = { instanceId: summary.instance_id,
    async prepare(request) {
      calls.push('prepare');
      const reference = { ...summary.intent, confirmation_scope: request.confirmation_scope };
      const value = { ...structuredClone(summary), intent: reference, request: structuredClone(request.request),
        idempotency_key: request.idempotency_key, status: { ...structuredClone(summary.status), intent: reference } };
      return state.prepare(state.transform(value));
    },
    async resolve(request) { calls.push('resolve'); return { ...structuredClone(summary.status), intent: request.intent }; },
    async confirm() { state.uploads++; throw new Error('No upload allowed'); },
    async revoke() { throw new Error('Unused'); },
  };
  const options = {
    context: () => selection.current()?.context ?? null,
    readiness: async () => ({ instance_id: summary.instance_id, compatible: true, health: 'healthy', phase: 'ready', admission_open: true }),
    observeRun: async () => { throw new Error('Unused'); },
    showMessageBox: async (value) => { state.prompts.push(value); return { response: 0 }; },
    readCredential: () => { state.reads++; throw new Error('No credential read allowed'); },
    now: () => Date.parse(summary.created_at) + 1000,
  };
  const profiles = { instanceId: summary.instance_id,
    register: async (request) => ({ ...envelope(), record: profile, receipt: { ...receipt(), idempotency_key: request.idempotency_key } }),
  };
  agent = new NativeDesktopAgent(profiles, generation, options);
  t.after(() => { selection.close(); agent.close(); });
  async function select() { return selection.select(workspace.id, session.id); }
  async function initialize() {
    await select();
    assert.equal((await agent.register(documents().RegisterRequest, 'TEST_ROOT_BINDING_ABSENT')).outcome, 'observed');
  }
  const request = () => ({ ...prepareRequest(), confirmation_scope: selection.current().context.confirmationScope });
  return { agent, selection, summary, state, generation, options, profile, calls, initialize, select, request };
}

test('authenticated metadata selection needs no root identity; original prepare summary owns it through native cancellation', async (t) => {
  const f = fixture(t);
  await f.initialize();
  const original = f.selection.current();
  assert.equal(Object.hasOwn(original.context, 'rootIdentity'), false);
  const item = await f.agent.prepare('config_one', f.request());
  assert.equal(item.summary.root_identity, f.summary.root_identity);
  assert.equal(Object.isFrozen(item.summary), true);
  assert.equal(f.selection.current(), original);
  assert.equal(Object.hasOwn(original.context, 'rootIdentity'), false);
  assert.deepEqual(await f.agent.confirm(item.handle), { outcome: 'cancelled' });
  assert.ok(JSON.stringify(f.state.prompts).includes(f.summary.root_identity));
  assert.equal(f.state.reads, 0); assert.equal(f.state.uploads, 0);
});

test('same-key prepare cannot replace the original bound root identity', async (t) => {
  const f = fixture(t);
  await f.initialize();
  const request = f.request(), original = await f.agent.prepare('config_one', request);
  f.state.transform = (value) => ({ ...value, root_identity: 'different_original_root' });
  await assert.rejects(f.agent.prepare('config_one', request), { code: 'GENERATION_EVIDENCE_MISMATCH' });
  assert.equal(original.summary.root_identity, f.summary.root_identity);
  assert.deepEqual(await f.agent.confirm(original.handle), { outcome: 'cancelled' });
  assert.equal(f.state.reads, 0); assert.equal(f.state.uploads, 0);
});

test('a new root identity is scoped to a separately prepared intent, never the selected metadata', async (t) => {
  const f = fixture(t);
  await f.initialize();
  const first = await f.agent.prepare('config_one', f.request());
  f.state.transform = (value) => {
    const intent = { ...value.intent, intent_id: 'intent_two', sha256: 'f'.repeat(64) };
    return { ...value, intent, status: { ...value.status, intent }, root_identity: 'another_verified_identity' };
  };
  const second = await f.agent.prepare('config_one', { ...f.request(), idempotency_key: 'second_key' });
  assert.notEqual(second.handle, first.handle);
  assert.equal(second.summary.root_identity, 'another_verified_identity');
  assert.equal(first.summary.root_identity, f.summary.root_identity);
  assert.equal(Object.hasOwn(f.selection.current().context, 'rootIdentity'), false);
});

test('metadata and prepare mismatches never become confirmable handles', async (t) => {
  for (const change of [
    (value) => ({ ...value, workspace_id: 'different_workspace' }),
    (value) => ({ ...value, session_id: 'different_session' }),
    (value) => ({ ...value, canonical_root: 'D:\\different_root' }),
    (value) => ({ ...value, root_identity: '' }),
  ]) {
    const f = fixture(t); await f.initialize(); f.state.transform = change;
    await assert.rejects(f.agent.prepare('config_one', f.request()));
    assert.equal(f.state.prompts.length, 0);
    assert.equal(f.state.reads, 0); assert.equal(f.state.uploads, 0);
  }
});

test('late prepare cannot replace main selection after document, connection, instance or reselection changes', async (t) => {
  for (const change of ['document', 'connection', 'instanceId', 'reselect']) {
    const f = fixture(t); await f.initialize();
    const entered = deferred(), reply = deferred();
    f.state.prepare = async (value) => { entered.resolve(value); return reply.promise; };
    const pending = f.agent.prepare('config_one', f.request()), original = await entered.promise;
    if (change === 'reselect') await f.select();
    else f.state.owner = { ...f.state.owner, [change]: change === 'instanceId' ? 'instance_two' : {} };
    reply.resolve(original);
    await assert.rejects(pending, { code: 'GENERATION_SELECTION_CHANGED' });
    assert.equal(f.state.prompts.length, 0);
    assert.equal(f.state.reads, 0); assert.equal(f.state.uploads, 0);
  }
});

test('previously prepared reference remains readable but cannot prompt after selection replacement', async (t) => {
  const f = fixture(t); await f.initialize();
  const item = await f.agent.prepare('config_one', f.request());
  await f.select();
  await assert.rejects(f.agent.confirm(item.handle), { code: 'GENERATION_SELECTION_CHANGED' });
  assert.equal((await f.agent.resolve(item.handle)).intent.intent_id, item.summary.intent.intent_id);
  assert.equal(f.state.prompts.length, 0);
  assert.equal(f.state.reads, 0); assert.equal(f.state.uploads, 0);
});

test('an independently observed optional main root identity must still match the prepared identity', async (t) => {
  const f = fixture(t); await f.initialize();
  const context = { ...f.selection.current().context, rootIdentity: 'observed_elsewhere' };
  const broker = new NativeGenerationBroker(f.generation, { ...f.options, context: () => context,
    credentialBindings: [{ provider: f.profile.provider_binding, credentialEnv: 'TEST_ROOT_BINDING_ABSENT' }] });
  t.after(() => broker.close());
  await assert.rejects(broker.prepare(f.request()), { code: 'GENERATION_EVIDENCE_MISMATCH' });
  assert.equal(f.state.prompts.length, 0);
});
