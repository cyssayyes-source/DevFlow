import assert from 'node:assert/strict';
import { mkdtemp, mkdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { EventEmitter } from 'node:events';
import { fileURLToPath } from 'node:url';
import { AppDialogBroker } from '../dist/electron/main/appDialog.js';

const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const root = await mkdtemp(path.join(desktop, '.test-app-dialog-'));
const handlers = new Map();
const ipc = { handle: (name, callback) => handlers.set(name, callback), removeHandler: (name) => handlers.delete(name) };
const window = new EventEmitter();
window.isDestroyed = () => false;
window.webContents = { send: (channel, request) => { window.lastRequest = { channel, request }; } };
const broker = new AppDialogBroker(ipc, () => window, (event) => event.sender === window.webContents);
try {
  const pending = broker.request(window, { kind: 'message', title: 'Confirm', message: 'Proceed?', buttons: ['Cancel', 'Continue'] });
  const request = window.lastRequest.request;
  assert.equal(window.lastRequest.channel, 'app-dialog:request');
  assert.equal(await handlers.get('app-dialog:respond')({ sender: {}, senderFrame: {} }, request.id, { response: 1 }), false);
  assert.equal(await handlers.get('app-dialog:respond')({ sender: window.webContents }, request.id, { response: 1 }), true);
  assert.deepEqual(await pending, { response: 1 });

  const directory = path.join(root, 'models');
  await mkdir(directory);
  const picker = broker.request(window, { kind: 'picker', title: 'Select', message: 'Folder', pickerKind: 'directory' });
  const pickerId = window.lastRequest.request.id;
  const listed = await handlers.get('app-dialog:list-directory')({ sender: window.webContents }, pickerId, directory);
  assert.equal(listed.ok, true);
  assert.equal(listed.path, directory);
  assert.deepEqual(listed.entries, []);
  assert.equal((await handlers.get('app-dialog:list-directory')({ sender: {}, senderFrame: {} }, pickerId, directory)).ok, false);
  broker.cancelPending();

  const controller = new AbortController();
  const aborting = broker.request(window, { kind: 'picker', title: 'Select', message: 'Folder', pickerKind: 'directory' }, controller.signal);
  const abortedId = window.lastRequest.request.id;
  controller.abort();
  assert.deepEqual(await aborting, { response: 0, canceled: true });
  assert.deepEqual(window.lastRequest, { channel: 'app-dialog:cancel', request: abortedId });

  const canceled = broker.request(window, { kind: 'message', title: 'Confirm', message: 'Proceed?' });
  window.emit('closed');
  assert.deepEqual(await canceled, { response: 0, canceled: true });
} finally {
  broker.close();
  assert.equal(path.dirname(root), desktop);
  assert.ok(path.basename(root).startsWith('.test-app-dialog-'));
  await rm(root, { recursive: true, force: true });
}
