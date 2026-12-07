import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { test } from 'node:test';
import { NativeGenerationDialog } from '../dist/electron/main/backend/nativeGenerationDialog.js';
import { NativeGenerationBroker } from '../dist/electron/main/backend/generationBroker.js';
import { prepared, prepareRequest, status } from './generation-fixtures.mjs';

function deferred() { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; }
function fixture() {
  const window = new EventEmitter();
  window.isDestroyed = () => false;
  window.webContents = new EventEmitter();
  window.webContents.isDestroyed = () => false;
  let document = {};
  const replies = [];
  const calls = [];
  const dialog = new NativeGenerationDialog(() => ({ window, document }), { showMessageBox: async (owner, options) => {
    calls.push({ owner, options });
    const reply = deferred(); replies.push(reply); return reply.promise;
  } });
  return { dialog, window, calls, replies, replace: () => { document = {}; } };
}
const options = { message: 'Authorize this Run?', buttons: ['Cancel', 'Authorize Run'], defaultId: 0, cancelId: 0 };
function detached(f) {
  assert.equal(f.window.listenerCount('closed'), 0);
  for (const event of ['destroyed', 'render-process-gone', 'did-start-navigation']) assert.equal(f.window.webContents.listenerCount(event), 0);
}

test('native dialog is parented to the original window, keeps Cancel default and bounds concurrent prompts', async () => {
  const f = fixture();
  const pending = f.dialog.showMessageBox(options);
  assert.equal(f.calls[0].owner, f.window);
  assert.deepEqual(f.calls[0].options.buttons, options.buttons);
  assert.equal(f.calls[0].options.defaultId, 0);
  assert.ok(f.calls[0].options.signal instanceof AbortSignal);
  assert.equal(Object.hasOwn(options, 'signal'), false);
  await assert.rejects(f.dialog.showMessageBox(options), { code: 'GENERATION_CONFIRMATION_PENDING' });
  f.replies[0].resolve({ response: 0 });
  assert.deepEqual(await pending, { response: 0 }); detached(f);
});

test('navigation, renderer exit, window close and explicit document invalidation abort the native prompt', async () => {
  for (const change of ['navigation', 'renderer', 'contents', 'window', 'invalidate', 'close']) {
    const f = fixture(), pending = f.dialog.showMessageBox(options);
    if (change === 'navigation') f.window.webContents.emit('did-start-navigation', {}, 'about:blank', false, true);
    else if (change === 'renderer') f.window.webContents.emit('render-process-gone');
    else if (change === 'contents') f.window.webContents.emit('destroyed');
    else if (change === 'window') f.window.emit('closed');
    else f.dialog[change]();
    assert.equal(f.calls[0].options.signal.aborted, true, change);
    f.replies[0].resolve({ response: 1 });
    await assert.rejects(pending, { code: 'GENERATION_SELECTION_CHANGED' }); detached(f);
  }
});

test('a late reply cannot transfer consent to a replacement main document', async () => {
  const f = fixture(), pending = f.dialog.showMessageBox(options);
  f.replace(); f.replies[0].resolve({ response: 1 });
  await assert.rejects(pending, { code: 'GENERATION_SELECTION_CHANGED' }); detached(f);
  const second = f.dialog.showMessageBox(options);
  f.window.webContents.emit('did-start-navigation', {}, 'about:blank', false, false);
  assert.equal(f.calls[1].options.signal.aborted, false);
  f.replies[1].resolve({ response: 1 });
  assert.deepEqual(await second, { response: 1 }); detached(f);
});

test('unavailable owners and native failures expose fixed errors and release listeners', async () => {
  const unavailable = new NativeGenerationDialog(() => null, { showMessageBox: () => { throw new Error('must not open'); } });
  await assert.rejects(unavailable.showMessageBox(options), { code: 'GENERATION_DIALOG_UNAVAILABLE' });
  const f = fixture();
  const broken = new NativeGenerationDialog(() => ({ window: f.window, document: f }), { showMessageBox: async () => { throw new Error('PRIVATE_NATIVE_ERROR'); } });
  await assert.rejects(broken.showMessageBox(options), (error) => error.code === 'GENERATION_DIALOG_UNAVAILABLE'
    && !error.message.includes('PRIVATE_NATIVE_ERROR')); detached(f);
  f.dialog.close();
  await assert.rejects(f.dialog.showMessageBox(options), { code: 'GENERATION_DIALOG_UNAVAILABLE' });
});

test('original broker cannot read a credential after native-owner navigation even if the native reply approves', async () => {
  const f = fixture(), summary = prepared();
  let reads = 0, sends = 0;
  const broker = new NativeGenerationBroker({ instanceId: summary.instance_id, prepare: async () => summary,
    resolve: async () => status(), confirm: async () => { sends++; throw new Error('must not send'); },
    revoke: async () => { throw new Error('unused'); } }, {
    credentialBindings: [{ provider: summary.provider_binding, credentialEnv: 'TEST_GENERATION_ABSENT' }],
    context: () => ({ workspaceId: summary.workspace_id, sessionId: summary.session_id, canonicalRoot: summary.canonical_root,
      rootIdentity: summary.root_identity, confirmationScope: summary.intent.confirmation_scope }),
    readiness: async () => ({ instance_id: summary.instance_id, compatible: true, health: 'healthy', phase: 'ready', admission_open: true }),
    observeRun: async () => { throw new Error('unused'); }, showMessageBox: f.dialog.showMessageBox,
    readCredential: () => { reads++; throw new Error('must not read'); }, now: () => Date.parse(summary.created_at) + 1000,
  });
  const item = await broker.prepare(prepareRequest());
  const pending = broker.confirm(item.handle);
  while (!f.calls.length) await new Promise((resolve) => setImmediate(resolve));
  f.window.webContents.emit('did-start-navigation', {}, 'about:blank', false, true);
  f.replies[0].resolve({ response: 1 });
  await assert.rejects(pending, { code: 'GENERATION_SELECTION_CHANGED' });
  assert.equal(reads, 0); assert.equal(sends, 0); detached(f); broker.close(); f.dialog.close();
});
