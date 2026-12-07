import assert from 'node:assert/strict';
import { mkdtemp, mkdir, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { WorkspaceDirectoryBroker } from '../dist/electron/main/workspaceDirectory.js';

async function fixture(t) {
  const root = await mkdtemp(path.join(tmpdir(), 'devflow-directory-'));
  t.after(async () => {
    assert.equal(path.dirname(root), path.resolve(tmpdir()));
    assert.ok(path.basename(root).startsWith('devflow-directory-'));
    await rm(root, { recursive: true, force: true, maxRetries: 3 });
  });
  const selected = path.join(root, 'chosen');
  const alternate = path.join(root, 'alternate');
  await mkdir(selected);
  await mkdir(alternate);
  return { root, selected, alternate };
}
const pick = (path) => async () => ({ canceled: false, filePaths: [path] });
const current = () => true;
const refused = /DIRECTORY_SELECTION_FAILED/;

test('only the opaque selection consumes the canonical main-owned path once', async (t) => {
  const { selected, alternate } = await fixture(t);
  const owner = new WorkspaceDirectoryBroker();
  const view = await owner.select(pick(selected), current);
  assert.deepEqual(Object.keys(view).sort(), ['name', 'path', 'selectionId']);
  assert.equal(view.path, await realpath(selected));
  assert.equal(view.name, 'chosen');
  assert.match(view.selectionId, /^[a-f0-9-]{36}$/);
  assert.equal(Object.isFrozen(view), true);
  for (const forged of [selected, alternate, { selectionId: view.selectionId, path: alternate }, undefined]) {
    await assert.rejects(owner.take(forged), refused);
  }
  const accepted = owner.take(view.selectionId);
  await assert.rejects(owner.take(view.selectionId), refused);
  assert.equal(await accepted, await realpath(selected));
  await assert.rejects(owner.take(view.selectionId), refused);
});

test('successful replacement revokes the prior choice while dialog cancellation keeps it', async (t) => {
  const { selected, alternate } = await fixture(t);
  const owner = new WorkspaceDirectoryBroker();
  const first = await owner.select(pick(selected), current);
  assert.equal(await owner.select(async () => ({ canceled: true, filePaths: [] }), current), null);
  assert.equal(await owner.take(first.selectionId), await realpath(selected));
  const second = await owner.select(pick(selected), current);
  const third = await owner.select(pick(alternate), current);
  assert.notEqual(second.selectionId, third.selectionId);
  await assert.rejects(owner.take(second.selectionId), refused);
  assert.equal(await owner.take(third.selectionId), await realpath(alternate));
});

test('selection expires at five minutes even after a cancelled dialog', async (t) => {
  const { selected } = await fixture(t);
  let now = 0;
  const owner = new WorkspaceDirectoryBroker({ now: () => now });
  const first = await owner.select(pick(selected), current);
  now = 299_999;
  await owner.select(async () => ({ canceled: true, filePaths: [] }), current);
  now = 300_000;
  await assert.rejects(owner.take(first.selectionId), refused);
  now = 0;
  await assert.rejects(owner.take(first.selectionId), refused);
});

test('navigation and modal cancellation revoke held and in-flight choices', async (t) => {
  const { selected } = await fixture(t);
  const owner = new WorkspaceDirectoryBroker();
  const first = await owner.select(pick(selected), current);
  owner.resetRenderer();
  await assert.rejects(owner.take(first.selectionId), refused);
  let reply;
  const pending = owner.select(() => new Promise((resolve) => { reply = resolve; }), current);
  const rejected = assert.rejects(pending, refused);
  owner.resetRenderer();
  assert.equal(await owner.select(() => { throw new Error('second native dialog'); }, current), null);
  reply({ canceled: false, filePaths: [selected] });
  await rejected;
  const next = await owner.select(pick(selected), current);
  assert.equal(await owner.take(next.selectionId), await realpath(selected));
});

test('an open picker blocks consumption and duplicate native dialogs', async (t) => {
  const { selected } = await fixture(t);
  const owner = new WorkspaceDirectoryBroker();
  const first = await owner.select(pick(selected), current);
  let reply;
  const pending = owner.select(() => new Promise((resolve) => { reply = resolve; }), current);
  assert.equal(await owner.select(() => { throw new Error('second native dialog'); }, current), null);
  await assert.rejects(owner.take(first.selectionId), refused);
  reply({ canceled: true, filePaths: [] });
  assert.equal(await pending, null);
  assert.equal(await owner.take(first.selectionId), await realpath(selected));
});

test('changed renderer ownership is checked before and after filesystem inspection', async (t) => {
  const { selected } = await fixture(t);
  for (const firstValid of [false, true]) {
    const owner = new WorkspaceDirectoryBroker();
    let calls = 0;
    await assert.rejects(owner.select(pick(selected), () => firstValid && ++calls === 1), refused);
  }
});

test('a renamed selected directory cannot authorize its replacement', async (t) => {
  const { root, selected } = await fixture(t);
  const owner = new WorkspaceDirectoryBroker();
  const first = await owner.select(pick(selected), current);
  await rename(selected, path.join(root, 'original'));
  await mkdir(selected);
  await assert.rejects(owner.take(first.selectionId), refused);
  const next = await owner.select(pick(selected), current);
  assert.equal(await owner.take(next.selectionId), await realpath(selected));
});

test('navigation during consume invalidates the result and leaves no reusable grant', async (t) => {
  const { selected } = await fixture(t);
  const owner = new WorkspaceDirectoryBroker();
  const view = await owner.select(pick(selected), current);
  const taking = owner.take(view.selectionId);
  owner.resetRenderer();
  await assert.rejects(taking, refused);
  await assert.rejects(owner.take(view.selectionId), refused);
});

test('invalid native selections fail without disclosing private filesystem errors', async (t) => {
  const { root, selected } = await fixture(t);
  const file = path.join(root, 'private-file');
  await writeFile(file, 'private');
  const owner = new WorkspaceDirectoryBroker();
  for (const paths of [[], [selected, root], ['relative'], [file], [path.join(root, 'private-missing')]]) {
    await assert.rejects(owner.select(async () => ({ canceled: false, filePaths: paths }), current),
      (error) => error.message === 'DIRECTORY_SELECTION_FAILED' && error.cause === undefined);
  }
  await assert.rejects(owner.select(async () => { throw new Error('private native path'); }, current),
    (error) => error.message === 'DIRECTORY_SELECTION_FAILED');
});
