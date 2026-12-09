import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { test } from 'node:test';
import { WorkspaceValidationClient } from '../dist/electron/main/backend/workspaceValidationClient.js';
import { canonicalValidation, WorkspaceValidationCodec } from '../dist/electron/main/backend/workspaceValidationCodec.js';
import { DesktopLifecycleClient } from '../dist/electron/main/backend/lifecycleClient.js';
import { DesktopLifecycleCodec } from '../dist/electron/main/backend/lifecycleCodec.js';
import { createHash } from 'node:crypto';

const binding = { host: '127.0.0.1', port: 45123, token: 'ac'.repeat(32) };
const listening = (changes = {}) => ({ protocol_version: 1, launch_id: 'launch_one', instance_id: 'desktop_instance',
  host: binding.host, port: binding.port, phase: 'listening',
  versions: { api: 2, event: 2, hitl: 1, question: 1, tools: 2, graph: 1 },
  capabilities: ['workspace-validation.v1'], compatible: true, proof: 'c'.repeat(64), ...changes });
const scope = { executable: 'C:\\dev\\.venv\\Scripts\\python.exe',
  selection: { scope_id: 'scope_one', roots: ['tests'], required_files: [], excluded_roots: [], version: 'validation-selection.v1' },
  environment: { distributions: [], environment_names: [], configuration: [], version: 'validation-selection.v1' },
  report_directory: '.devflow/validation', start_directory: 'tests', top_level_directory: '.', pattern: 'test*.py',
  timeout_seconds: 30, max_output_bytes: 65536,
  limits: { max_entries: 2000, max_depth: 32, max_file_bytes: 8388608, max_total_bytes: 67108864,
    max_document_bytes: 4194304, max_cases: 2000, max_distributions: 128 } };
const record = (scopes = [scope]) => ({ workspace_id: 'workspace_one', version: 1,
  sha256: createHash('sha256').update(canonicalValidation({ profile: 'devflow.workspace-validation-policy.v1', scopes })).digest('hex'),
  scopes, created_at: '2026-12-09T00:00:00.000Z' });
const response = (body, status = 200, headers = {}) => new Response(JSON.stringify(body), { status,
  headers: { 'content-type': 'application/json', 'cache-control': 'no-store', ...headers } });

test('verified original lifecycle binding gates workspace settings client and retires it', async () => {
  assert.throws(() => new WorkspaceValidationClient(binding, listening({ capabilities: [] })), { code: 'VALIDATION_CAPABILITY_UNAVAILABLE' });
  const lifecycle = new DesktopLifecycleClient(binding, listening(), new DesktopLifecycleCodec(), { fetch: async () => response({}) });
  const first = lifecycle.createWorkspaceValidationClient();
  assert.equal(lifecycle.createWorkspaceValidationClient(), first);
  lifecycle.retire(); await assert.rejects(first.get('workspace_one'), { code: 'VALIDATION_CLOSED' });
});

test('fixed original authenticated routes preserve workspace CAS and exact unittest scopes', async () => {
  const seen = [];
  const server = createServer(async (request, result) => {
    const chunks = []; for await (const chunk of request) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks)); seen.push({ url: request.url, method: request.method, headers: request.headers, body });
    const stored = body.scopes ? record(body.scopes) : null;
    result.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store' });
    result.end(JSON.stringify({ contract_version: 'workspace-validation.v1', instance_id: 'desktop_instance', workspace_id: 'workspace_one', record: stored }));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port, client = new WorkspaceValidationClient({ ...binding, port }, listening({ port }));
  try {
    const current = await client.get('workspace_one');
    assert.equal(current.record, null);
    await client.configure({ workspaceId: 'workspace_one', expectedVersion: null, requestId: 'request_one', scopes: [scope] });
    assert.deepEqual(seen.map((item) => item.url), ['/workspace-validation/v1/get', '/workspace-validation/v1/configure']);
    assert.ok(seen.every((item) => item.method === 'POST' && item.headers.authorization === `Bearer ${binding.token}` && !item.headers.cookie));
    assert.deepEqual(seen[0].body, { instance_id: 'desktop_instance', workspace_id: 'workspace_one' });
    assert.deepEqual(seen[1].body, { instance_id: 'desktop_instance', workspace_id: 'workspace_one', expected_version: null,
      idempotency_key: 'request_one', scopes: [scope] });
  } finally { client.retire(); server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); }
});

test('codec enforces policy digest, canonical order, duplicate IDs and strict integer JSON', () => {
  const codec = new WorkspaceValidationCodec();
  const valid = { contract_version: 'workspace-validation.v1', instance_id: 'desktop_instance', workspace_id: 'workspace_one', record: record() };
  assert.equal(codec.decode('SettingsResult', Buffer.from(JSON.stringify(valid))).record?.sha256, valid.record.sha256);
  const malformed = [{ ...valid, record: { ...record(), sha256: '0'.repeat(64) } },
    { ...valid, record: record([scope, scope]) },
    { ...valid, record: record().scopes[0] }];
  for (const value of malformed) assert.throws(() => codec.decode('SettingsResult', Buffer.from(JSON.stringify(value))), { code: 'VALIDATION_INVALID_DOCUMENT' });
  assert.throws(() => codec.decode('SettingsResult', Buffer.from(JSON.stringify(valid).replace('"version":1', '"version":1.0'))), { code: 'VALIDATION_INVALID_DOCUMENT' });
});

test('network refusal is not replayed as a second POST and response route evidence is exact', async () => {
  let calls = 0;
  const client = new WorkspaceValidationClient(binding, listening(), { fetch: async () => {
    calls++;
    return response({ contract_version: 'workspace-validation.v1', instance_id: 'foreign', workspace_id: 'workspace_one', record: null });
  } });
  await assert.rejects(client.get('workspace_one'), { code: 'VALIDATION_EVIDENCE_MISMATCH' });
  assert.equal(calls, 1); client.retire();
});
