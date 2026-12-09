import assert from 'node:assert/strict';
import { mkdtemp, mkdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ApplicationBackend } from '../dist/electron/main/backend/applicationBackend.js';

const desktop = fileURLToPath(new URL('../', import.meta.url));
const installation = path.join(process.env.DEVFLOW_TEST_APPLICATION ?? desktop, '.backend-runtime');
const directory = await mkdtemp(path.join(tmpdir(), 'devflow-named-application-'));
const backend = new ApplicationBackend(installation, path.join(directory, 'data'), { mode: 'logical_tools_agent' });
const started = performance.now();
try {
  await mkdir(path.join(directory, 'workspace'));
  await backend.start();
  assert.equal(backend.state.phase, 'ready', backend.state.code);
  for (const capability of ['logical-observation.v2', 'local-index.v1', 'workspace-validation.v1']) {
    assert.ok(backend.state.capabilities.includes(capability), capability);
  }
  assert.equal((await backend.status()).health, 'healthy');
  const index = backend.localIndexClient();
  const validation = backend.workspaceValidationClient();
  assert.ok(index);
  assert.ok(validation);
  assert.equal((await index.status()).status.enabled, false);
  const transport = backend.workbenchTransport(true);
  assert.ok(transport);
  const workspace = (await transport.request({ operation: 'createWorkspace', body: {
    name: 'Installed product smoke', root: path.join(directory, 'workspace'),
  } })).body;
  assert.equal((await validation.get(workspace.id)).record, null);
  assert.equal(await backend.cancelAndExit(), true, backend.state.code);
  assert.equal(backend.state.phase, 'stopped');
  assert.deepEqual(backend.state.shutdown, { activeRuns: 0, pendingDrain: [] });
  assert.equal(backend.localIndexClient(), undefined);
  assert.equal(backend.workspaceValidationClient(), undefined);
  await assert.rejects(index.status(), { code: 'INDEX_CLOSED' });
  await assert.rejects(validation.get(workspace.id), { code: 'VALIDATION_CLOSED' });
  console.log(JSON.stringify({ elapsedMs: Math.round(performance.now() - started),
    installedArtifact: true, mode: 'logical_tools_agent', runsCreated: 0,
    verified: ['readiness', 'index_disabled', 'workspace_policy_unconfigured', 'safe_exit', 'clients_retired'] }));
} finally {
  if (!await backend.cancelAndExit()) throw new Error(`Unverified cleanup; retained ${directory}`);
  assert.equal(path.dirname(directory), path.resolve(tmpdir()));
  assert.ok(path.basename(directory).startsWith('devflow-named-application-'));
  await rm(directory, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
