import assert from 'node:assert/strict';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { test } from 'node:test';
import { SkillSourcesIpc } from '../dist/electron/main/backend/skillSourcesIpc.js';
import { WorkspaceDirectoryBroker } from '../dist/electron/main/workspaceDirectory.js';

test('Skill root path stays in main and the native selection is consumed once', async (t) => {
  const parent = join(process.cwd(), 'build', 'test-skill-source-ipc');
  await mkdir(parent, { recursive: true });
  const directory = await mkdtemp(join(parent, 'selected-'));
  t.after(() => rm(directory, { recursive: true, force: true }));
  const handlers = new Map();
  const calls = [];
  const response = { source_id: 'user-skills', scope: 'user', workspace_id: null,
    root_name: 'selected', enabled: true, config_version: 1 };
  const transport = { async manageSkillSources(request) {
    calls.push(request);
    return request.operation === 'listSkillSources' ? { sources: [] } : { source: response };
  } };
  const ipc = new SkillSourcesIpc({ handle: (channel, handler) => handlers.set(channel, handler),
    removeHandler: (channel) => handlers.delete(channel) }, () => true, new WorkspaceDirectoryBroker(),
  async () => ({ canceled: false, filePaths: [directory] }), () => transport);
  t.after(() => ipc.close());
  const event = {};

  const selection = await handlers.get('skill-sources:select-directory')(event);

  assert.match(selection.name, /^selected-/);
  assert.equal(Object.hasOwn(selection, 'path'), false);
  const result = await handlers.get('skill-sources:manage')(event, {
    operation: 'register', selectionId: selection.selectionId, sourceId: 'user-skills',
    scope: 'user', workspaceId: null, expectedVersion: null,
  });
  assert.deepEqual(result, { ok: true, source: response });
  assert.equal(calls[0].root_path, directory);

  const userSources = await handlers.get('skill-sources:manage')(event, {
    operation: 'list', workspaceId: null, includeDisabled: true,
  });
  assert.deepEqual(userSources, { ok: true, sources: [] });
  assert.deepEqual(calls[1], { operation: 'listSkillSources', workspace_id: null, include_disabled: true });

  const replay = await handlers.get('skill-sources:manage')(event, {
    operation: 'register', selectionId: selection.selectionId, sourceId: 'user-skills',
    scope: 'user', workspaceId: null, expectedVersion: null,
  });
  assert.equal(replay.ok, false);
  assert.equal(calls.length, 2);
});
