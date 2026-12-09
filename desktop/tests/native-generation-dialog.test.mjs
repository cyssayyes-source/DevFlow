import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { test } from 'node:test';
import { NativeGenerationDialog } from '../dist/electron/main/backend/nativeGenerationDialog.js';
import { NativeGenerationBroker } from '../dist/electron/main/backend/generationBroker.js';
import { prepared, prepareRequest, status } from './generation-fixtures.mjs';
import { generationConfirmationOptions } from '../dist/electron/main/backend/generationBroker.js';

function deferred() { let resolve; const promise = new Promise((done) => { resolve = done; }); return { promise, resolve }; }
function fixture() {
  const window = new EventEmitter();
  window.isDestroyed = () => false;
  window.getBounds = () => ({ x: 0, y: 0, width: 760, height: 420 });
  window.webContents = new EventEmitter();
  window.webContents.isDestroyed = () => false;
  let document = {};
  const replies = [];
  const calls = [];
  let display = { id: 1, scaleFactor: 1, workArea: { x: 0, y: 0, width: 1280, height: 720 } };
  const displays = { getDisplayMatching: () => display };
  const dialog = new NativeGenerationDialog(() => ({ window, document }), { showMessageBox: async (owner, options) => {
    calls.push({ owner, options });
    const reply = deferred(); replies.push(reply); return reply.promise;
  } }, displays);
  return { dialog, window, calls, replies, displays, replace: () => { document = {}; },
    setDisplay: (value) => { display = value; } };
}
const options = { message: 'Authorize this Run?', buttons: ['Cancel', 'Authorize Run'], defaultId: 0, cancelId: 0 };
function detached(f) {
  assert.equal(f.window.listenerCount('closed'), 0);
  for (const event of ['destroyed', 'render-process-gone', 'did-start-navigation']) assert.equal(f.window.webContents.listenerCount(event), 0);
}

test('every summary line is reviewed before final authorization and Back preserves exact content', async () => {
  const f = fixture();
  const original = generationConfirmationOptions(prepared(), 'TEST_GENERATION_ABSENT');
  const pending = f.dialog.showMessageBox(original);
  assert.deepEqual(f.calls[0].options.buttons, ['Cancel', 'Next']);
  f.replies[0].resolve({ response: 1 });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(f.calls[1].options.buttons, ['Cancel', 'Next', 'Back']);
  f.replies[1].resolve({ response: 2 });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(f.calls[2].options.detail, f.calls[0].options.detail);
  const pages = [];
  for (let index = 2; ; index++) {
    const current = f.calls[index].options;
    assert.equal(current.defaultId, 0);
    assert.equal(current.cancelId, 0);
    assert.ok(current.detail.split('\n').length <= 12);
    assert.equal(current.detail.startsWith('  '), false);
    pages.push(current.detail);
    f.replies[index].resolve({ response: 1 });
    if (current.buttons[1] === 'Authorize Run') break;
    assert.equal(current.buttons[1], 'Next');
    await new Promise((resolve) => setImmediate(resolve));
  }
  assert.deepEqual(await pending, { response: 1 });
  assert.equal(pages.join('\n'), original.detail);
  detached(f);
});

test('cancellation and document invalidation between pages never authorize or keep listeners', async () => {
  for (const operation of ['cancel', 'navigate']) {
    const f = fixture();
    const pending = f.dialog.showMessageBox(generationConfirmationOptions(prepared(), 'TEST_ABSENT'));
    f.replies[0].resolve({ response: 1 });
    await new Promise((resolve) => setImmediate(resolve));
    if (operation === 'cancel') {
      f.replies[1].resolve({ response: 0 });
      assert.deepEqual(await pending, { response: 0 });
    } else {
      f.window.webContents.emit('did-start-navigation', {}, 'about:blank', false, true);
      f.replies[1].resolve({ response: 1 });
      await assert.rejects(pending, { code: 'GENERATION_SELECTION_CHANGED' });
    }
    assert.equal(f.calls.length, 2);
    detached(f);
  }
});

test('unreviewable work area and changed display refuse before consent', async () => {
  const f = fixture();
  const display = { id: 1, scaleFactor: 2, workArea: { x: 0, y: 0, width: 639, height: 479 } };
  f.setDisplay(display);
  await assert.rejects(f.dialog.showMessageBox(options), { code: 'GENERATION_CONFIRMATION_TOO_LARGE' });
  assert.equal(f.calls.length, 0);
  f.setDisplay({ ...display, workArea: { ...display.workArea, width: 640, height: 480 } });
  const pending = f.dialog.showMessageBox(options);
  f.setDisplay({ ...display, id: 2, workArea: { ...display.workArea, width: 640, height: 480 } });
  f.replies[0].resolve({ response: 1 });
  await assert.rejects(pending, { code: 'GENERATION_SELECTION_CHANGED' });
  detached(f);
});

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
  const unavailable = new NativeGenerationDialog(() => null, { showMessageBox: () => { throw new Error('must not open'); } },
    { getDisplayMatching: () => { throw new Error('must not inspect'); } });
  await assert.rejects(unavailable.showMessageBox(options), { code: 'GENERATION_DIALOG_UNAVAILABLE' });
  const f = fixture();
  const broken = new NativeGenerationDialog(() => ({ window: f.window, document: f }),
    { showMessageBox: async () => { throw new Error('PRIVATE_NATIVE_ERROR'); } }, f.displays);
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
