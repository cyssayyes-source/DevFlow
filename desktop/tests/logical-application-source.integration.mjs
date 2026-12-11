import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createCipheriv, createDecipheriv, createHash, randomBytes } from 'node:crypto';
import { cp, mkdtemp, mkdir, readFile, realpath, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ApplicationBackend } from '../dist/electron/main/backend/applicationBackend.js';
import { LogicalGenerationIpc } from '../dist/electron/main/backend/generationIpc.js';
import { GenerationProfileJournal } from '../dist/electron/main/backend/generationProfileJournal.js';
import { GenerationAttemptJournal } from '../dist/electron/main/backend/generationAttemptJournal.js';

const repository = execFileSync('git', ['rev-parse', '--show-toplevel'], {
  cwd: fileURLToPath(new URL('../../', import.meta.url)), encoding: 'utf8', windowsHide: true }).trim();
const venv = process.env.DEVFLOW_CONTRACT_PYTHON ?? path.join(repository, '.venv/Scripts/python.exe');
const interpreter = execFileSync(venv, ['-I', '-B', '-c', 'import sys;print(sys._base_executable)'], { encoding: 'utf8', windowsHide: true }).trim();
const revision = process.env.DEVFLOW_ACCEPTANCE_REVISION ?? 'HEAD';
const baseline = execFileSync('git', ['rev-parse', '--verify', `${revision}^{tree}`],
  { cwd: repository, encoding: 'utf8', windowsHide: true }).trim();
const directory = await mkdtemp(path.join(tmpdir(), 'devflow-logical-application-'));
const installation = path.join(directory, 'installation'), sourceRoot = path.join(directory, 'source');
const application = path.join(installation, 'application'), data = path.join(directory, 'data'), project = path.join(directory, 'project');
const key = randomBytes(32), storage = { isEncryptionAvailable: () => true, getSelectedStorageBackend: () => 'test-aes-gcm',
  encryptString(text) { const iv = randomBytes(12), cipher = createCipheriv('aes-256-gcm', key, iv);
    const bytes = Buffer.concat([cipher.update(text, 'utf8'), cipher.final()]); return Buffer.concat([iv, cipher.getAuthTag(), bytes]); },
  decryptString(bytes) { const cipher = createDecipheriv('aes-256-gcm', key, bytes.subarray(0, 12)); cipher.setAuthTag(bytes.subarray(12, 28));
    return Buffer.concat([cipher.update(bytes.subarray(28)), cipher.final()]).toString('utf8'); } };
let backend, ipc, reads = 0, instance, workspace, session, prepared;
const started = performance.now();
function connect() {
  const handlers = new Map(), sender = {}, document = {};
  ipc = new LogicalGenerationIpc({ handle: (name, handler) => handlers.set(name, handler), removeHandler: (name) => handlers.delete(name) },
    (event) => event === sender, () => backend.logicalGenerationBackend(), () => document,
    { read() { reads++; throw new Error('Credential must remain unread'); } },
    new GenerationProfileJournal(path.join(directory, 'profiles'), storage), new GenerationAttemptJournal(path.join(directory, 'attempts'), storage));
  return async (name, ...args) => {
    const response = await handlers.get(`generation:${name}`)(sender, ...args);
    assert.equal(response.ok, true, JSON.stringify(response)); return response.value;
  };
}
try {
  const pythonSource = path.dirname(await realpath(interpreter));
  await mkdir(installation); await mkdir(sourceRoot); await mkdir(project);
  await writeFile(path.join(project, 'original.txt'), 'Original input');
  await cp(pythonSource, path.join(installation, 'python'), { recursive: true, errorOnExist: true, force: false,
    filter: (entry) => { const parts = path.relative(pythonSource, entry).split(path.sep);
      return !parts.includes('__pycache__') && !parts.includes('site-packages') && !entry.endsWith('.pyc'); } });
  const pythonBytes = await readFile(path.join(installation, 'python/python.exe'));
  await writeFile(path.join(installation, 'build.json'), JSON.stringify({ owner: 'devflow-desktop-runtime', format: 1,
    platform: process.platform, python_sha256: createHash('sha256').update(pythonBytes).digest('hex') }));
  const archive = path.join(directory, 'source.tar');
  execFileSync('git', ['archive', '--format=tar', '--output', archive, baseline, 'backend/src/devflow', 'backend/migrations', 'contracts'], { cwd: repository, windowsHide: true });
  execFileSync('tar', ['-xf', archive, '-C', sourceRoot], { windowsHide: true });
  const source = path.join(sourceRoot, 'backend/src/devflow');
  await mkdir(path.join(application, 'devflow'), { recursive: true });
  // The test-owned import bridge loads immutable backend sources and installed dependencies.
  await writeFile(path.join(application, 'devflow/__init__.py'),
    `import sys,importlib.util\nsys.path[:0]=[${JSON.stringify(sourceRoot)},${JSON.stringify(path.join(repository, '.venv/Lib/site-packages'))}]\n__path__=[${JSON.stringify(source)}]\n`
    + `__file__=${JSON.stringify(path.join(source, '__init__.py'))}\n__spec__=importlib.util.spec_from_file_location('devflow',__file__,submodule_search_locations=__path__)\n__loader__=__spec__.loader\n`
    + `def _network_guard(event,args):\n if event=='socket.connect' and args[1][0] not in ('127.0.0.1','::1'):\n  raise AssertionError('UNEXPECTED_OUTBOUND_CONNECTION')\n if event=='socket.getaddrinfo' and args[0] not in (None,'localhost','127.0.0.1','::1'):\n  raise AssertionError('UNEXPECTED_OUTBOUND_LOOKUP')\nsys.addaudithook(_network_guard)\n`);
  backend = new ApplicationBackend(installation, data, { mode: 'logical_agent' });
  await backend.start(); assert.equal(backend.state.phase, 'ready', backend.state.code);
  for (const cap of ['desktop-profiles.v2', 'desktop-generation.v2', 'desktop-generation.v3', 'logical-observation.v1', 'run.control', 'run.observe']) {
    assert.ok(backend.state.capabilities.includes(cap), cap);
  }
  for (const cap of ['desktop-profiles.v1', 'desktop-generation.v1', 'run.recover']) assert.ok(!backend.state.capabilities.includes(cap), cap);
  const composition = backend.logicalGenerationBackend(); assert.ok(composition);
  instance = composition.generationClient().instanceId;
  assert.equal(backend.profilesClient(), undefined); assert.equal(backend.generationClient(), undefined);
  const transport = backend.workbenchTransport(true);
  workspace = (await transport.request({ operation: 'createWorkspace', body: { name: 'Original', root: project } })).body;
  session = (await transport.request({ operation: 'createSession', body: { workspace_id: workspace.id, title: 'Original' } })).body;
  const invoke = connect();
  const mutation = await invoke('register-profile', { requestId: 'c105_profile_key', configId: 'c105_config', expectedVersion: null,
    providerId: 'openai', endpoint: 'https://EXAMPLE.invalid:443/v1/', modelId: 'offline-test-model',
    credential: { kind: 'environment', name: 'TEST_C105_ABSENT' }, thinking: false, streaming: true });
  assert.equal(mutation.outcome, 'observed');
  const profile = (await invoke('state')).profiles[0].record;
  assert.equal(profile.limits_mode, 'loop_only.v1'); assert.equal(profile.model_profile.adapter_version, 'langchain_attempt_v1');
  const selection = await invoke('select-workspace', { workspaceId: workspace.id, sessionId: session.id });
  prepared = await invoke('prepare-run', { requestId: 'c105_prepare', selectionId: selection.selectionId, configId: 'c105_config',
    text: 'Inspect original.txt', maxLoops: 7 });
  assert.equal(prepared.outcome, 'prepared'); assert.equal(prepared.status.run, null); assert.equal(reads, 0);
  const revoked = await invoke('revoke-run', { handle: prepared.handle, requestId: 'c105_unused_revoke' });
  assert.equal(revoked.status.state, 'revoked'); assert.equal(revoked.status.run, null);
  assert.equal((await invoke('resolve-run', prepared.handle)).status.state, 'revoked');
  ipc.close(); assert.equal(await backend.cancelAndExit(), true, backend.state.code);
  assert.equal(backend.logicalGenerationBackend(), undefined);
  assert.equal(composition.generationClient(), undefined);
  backend = new ApplicationBackend(installation, data, { mode: 'logical_agent' });
  await backend.start(); assert.equal(backend.state.phase, 'ready', backend.state.code);
  assert.notEqual(backend.logicalGenerationBackend().generationClient().instanceId, instance);
  const reopened = connect(), restored = (await reopened('state')).attempts[0];
  assert.equal(restored.handle, prepared.handle); assert.equal(restored.status.intent.instance_id, prepared.status.intent.instance_id);
  assert.equal((await reopened('resolve-run', restored.handle)).status.state, 'revoked');
  assert.equal((await backend.workbenchTransport(false).listWorkspaces()).items[0].id, workspace.id);
  assert.equal(reads, 0);
  ipc.close(); assert.equal(await backend.cancelAndExit(), true, backend.state.code);
  console.log(JSON.stringify({ baseline, elapsedMs: Math.round(performance.now() - started), credentialReads: reads, paid: false,
    installedArtifact: false, nativeWindow: false, verified: ['original_application_manifest_launcher', 'real_fd3_and_hmac',
      'logical_capability_set', 'empty_profile_register', 'main_ipc_authenticated_selection', 'logical_prepare', 'unused_revoke',
      'safe_shutdown', 'same_database_restart', 'encrypted_original_intent_resolution'] }));
} finally {
  ipc?.close();
  if (backend && !await backend.cancelAndExit()) throw new Error(`Unverified cleanup; retained ${directory}`);
  assert.equal(path.dirname(directory), path.resolve(tmpdir()));
  assert.ok(path.basename(directory).startsWith('devflow-logical-application-'));
  await rm(directory, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
}
