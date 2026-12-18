import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { once } from 'node:events';
import { createServer } from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';
import { BackendHttpTransport } from '../dist/electron/main/backend/httpTransport.js';
import { RunStore } from '../dist/electron/main/backend/runStore.js';

const root = fileURLToPath(new URL('../../', import.meta.url));
const codec = new FrozenV2BackendContractCodec();
let facts;
before(() => {
  facts = JSON.parse(execFileSync(path.join(root, '.venv/Scripts/python.exe'),
    [path.join(root, 'desktop/tests/catalog-history-producer.py')], { cwd: root, encoding: 'utf8', timeout: 150_000,
      env: { ...process.env, PYTHONPATH: `${path.join(root, 'backend/src')}${path.delimiter}${root}`, PYTHONUTF8: '1' },
      maxBuffer: 16 * 1024 * 1024 }));
});

test('the current desktop codec preserves actual historical tool versions, results and events after catalog installation', () => {
  for (const snapshot of [facts.before, facts.historical, facts.reopened]) codec.validateResponse('getRun', 200, snapshot);
  assert.deepEqual(facts.reopened, facts.historical);
  assert.equal(facts.before.tools.length, 0);
  assert.equal(facts.reopened.tools.length, 3);
  assert.deepEqual(facts.reopened.tools.map((tool) => [tool.tool_name, tool.tool_version, tool.status]), [
    ['native.read_file', 4, 'succeeded'], ['native.list_files', 4, 'succeeded'], ['native.search_text', 4, 'succeeded'],
  ]);
  assert.ok(facts.reopened.tools.every((tool) => typeof tool.result_ref === 'string'));
  assert.ok(Object.values(facts.new_tools).every((tool) => tool.version === 18));
  assert.deepEqual(new Set(facts.refused), new Set(['native.read_file', 'native.list_files', 'native.search_text']));
  for (const event of facts.events) codec.validateEvent({ id: `${event.run_id}:${event.seq}`,
    event: event.type, data: JSON.stringify(event) }, event);
  assert.equal(facts.events.filter((event) => event.type === 'tool.completed').length, 3);
  assert.equal(facts.events.some((event) => event.type === 'run.finished'), false);
  assert.equal(facts.reopened.run.status, 'running');
  assert.equal(facts.reopened.run.validation_status, 'not_run');
  assert.ok(facts.evidence.historical_commit.startsWith('b1dcade'));
  assert.equal(facts.evidence.historical_results_read_without_execution, true);
  assert.ok(facts.evidence.original_artifacts_verified > 3);
});

test('authenticated HTTP observation keeps the original Run catalog and opens SSE from its unchanged cursor', async (t) => {
  const requests = [];
  const token = 'h'.repeat(64);
  const snapshot = facts.reopened;
  const server = createServer((request, response) => {
    requests.push({ url: request.url, method: request.method, authorization: request.headers.authorization });
    if (request.headers.authorization !== `Bearer ${token}`) { response.writeHead(401); response.end(); return; }
    if (request.url === `/api/v2/runs/${snapshot.run.id}`) {
      response.writeHead(200, { 'content-type': 'application/json' });
      response.end(JSON.stringify(snapshot));
    } else if (request.url === `/api/v2/runs/${snapshot.run.id}/events?after_seq=${snapshot.run.last_event_seq}`) {
      response.writeHead(200, { 'content-type': 'text/event-stream' });
      response.flushHeaders();
    } else { response.writeHead(404); response.end(); }
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const transport = new BackendHttpTransport({ host: '127.0.0.1', port: server.address().port, token }, codec);
  const store = new RunStore({ runId: snapshot.run.id, sessionId: snapshot.run.session_id,
    workspaceId: snapshot.run.workspace_id }, transport);
  t.after(async () => {
    await store.close(); transport.disconnect(); server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  });
  const ready = new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Historical observation did not become ready')), 5000);
    t.after(() => clearTimeout(timeout));
    store.subscribe((state) => {
      if (state.connection === 'streaming') { clearTimeout(timeout); resolve(); }
    });
  });
  await ready;
  assert.deepEqual(store.state.snapshot, snapshot);
  assert.equal(store.state.stale, false);
  assert.equal(requests.length, 2);
  assert.ok(requests.every((request) => request.method === 'GET'));
  assert.equal(store.state.snapshot.run.status, 'running');
});
