import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DesktopLifecycleClient } from '../dist/electron/main/backend/lifecycleClient.js';
import { DesktopLifecycleCodec } from '../dist/electron/main/backend/lifecycleCodec.js';

const binding = { host: '127.0.0.1', port: 45123, token: 'bc'.repeat(32) };
const listening = {
  protocol_version: 1, launch_id: 'launch_one', instance_id: 'desktop_instance',
  host: binding.host, port: binding.port, phase: 'listening',
  versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 },
  capabilities: ['memory.v1', 'memory-candidates.v1'], compatible: true, proof: 'c'.repeat(64),
};
const workspaceId = 'workspace_one';
const details = { title: 'Fixture', content: 'Keep the fixture intact.', applies_when: '' };
const request = { operation: 'propose', workspaceId, runId: 'run_one', sourcePaths: ['pyproject.toml'], details };
const candidate = {
  id: 'candidate_one', scope: { type: 'workspace', id: workspaceId }, related: null, review: 'add',
  details, source_paths: request.sourcePaths,
  source: { run_id: 'run_one', run_status: 'failed', validation_status: 'not_run', result_message_id: 'result_one' },
};
function response(body, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: {
    'content-type': 'application/json', 'cache-control': 'no-store',
  } });
}
const result = (fields) => ({ contract_version: 'memory.v1', instance_id: listening.instance_id, ...fields });

test('candidate proposal uses the original trusted binding and strict workspace and Run checks', async () => {
  const sent = [];
  let returned = result({ candidate });
  const client = new DesktopLifecycleClient(binding, listening, new DesktopLifecycleCodec(), {
    fetch: async (url, init) => { sent.push({ url, init }); return response(returned); },
  });
  const signal = new AbortController().signal;
  assert.deepEqual(await client.manageMemoryCandidates({ ...request, workspaceSha256: 'a'.repeat(64) }, signal),
    { ok: false, code: 'INVALID_REQUEST' });
  assert.equal(sent.length, 0);
  const outcome = await client.manageMemoryCandidates(request, signal);
  assert.equal(outcome.ok, true);
  assert.equal(outcome.candidate.source.status, 'failed');
  assert.equal(sent[0].url, 'http://127.0.0.1:45123/memory/v1/candidate-propose');
  assert.equal(sent[0].init.headers.Authorization, 'Bearer ' + binding.token);
  assert.deepEqual(JSON.parse(sent[0].init.body), {
    instance_id: listening.instance_id, scope: 'workspace', workspace_id: workspaceId, user_intent: true,
    run_id: request.runId, source_paths: request.sourcePaths, details,
  });
  for (const changed of [
    result({ candidate, instance_id: 'foreign' }),
    result({ candidate: { ...candidate, scope: { type: 'workspace', id: 'foreign' } } }),
    result({ candidate: { ...candidate, source: { ...candidate.source, run_id: 'foreign' } } }),
  ]) {
    returned = changed;
    assert.deepEqual(await client.manageMemoryCandidates(request, signal),
      { ok: false, code: 'MEMORY_UNAVAILABLE', uncertain: true });
  }
  client.close();
});

test('review conflicts are definitive and an unknown outcome can replay the same key and edits', async () => {
  const sent = [];
  const client = new DesktopLifecycleClient(binding, listening, new DesktopLifecycleCodec(), {
    fetch: async (_url, init) => {
      sent.push(JSON.parse(init.body));
      if (sent.length === 1) return response({ error_code: 'MEMORY_CONFLICT' }, 409);
      if (sent.length === 2) throw new Error('connection lost');
      return response(result({ record: { scope: { type: 'workspace', id: workspaceId }, kind: 'task_experience' } }));
    },
  });
  const operation = { operation: 'review', workspaceId, candidateId: candidate.id, action: 'replace',
    requestId: 'review_request', edited: { ...details, applies_when: 'For fixture tests' } };
  const signal = new AbortController().signal;
  assert.deepEqual(await client.manageMemoryCandidates(operation, signal),
    { ok: false, code: 'MEMORY_CONFLICT', uncertain: false });
  assert.deepEqual(await client.manageMemoryCandidates(operation, signal),
    { ok: false, code: 'MEMORY_UNAVAILABLE', uncertain: true });
  assert.deepEqual(await client.manageMemoryCandidates(operation, signal), { ok: true, operation: 'review' });
  assert.deepEqual(sent[1], sent[2]);
  client.close();
});
