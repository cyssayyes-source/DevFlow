import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { OwnedBackend } from '../dist/electron/main/backend/ownedBackend.js';
import { NativeDesktopAgent } from '../dist/electron/main/backend/nativeDesktopAgent.js';
import { GenerationWorkspaceSelection } from '../dist/electron/main/backend/generationSelection.js';

const root = fileURLToPath(new URL('../../', import.meta.url));
const venv = path.join(root, '.venv/Scripts/python.exe');
const interpreter = execFileSync(venv, ['-I', '-c', 'import sys;print(sys._base_executable)'], { encoding: 'utf8' }).trim();
const directory = await mkdtemp(path.join(tmpdir(), 'devflow-native-agent-source-'));
const applicationDirectory = path.join(directory, 'application');
const dataDirectory = path.join(directory, 'data');
const project = path.join(directory, 'project');
const sourceRoot = path.join(directory, 'source');
const source = path.join(sourceRoot, 'backend/src/devflow');
const repository = execFileSync('git', ['rev-parse', '--show-toplevel'], { cwd: root, encoding: 'utf8', windowsHide: true }).trim();
const baseline = execFileSync('git', ['rev-parse', '--verify', '48f163b^{commit}'], { cwd: repository, encoding: 'utf8', windowsHide: true }).trim();
let owner;
let agent;
let selection;
let safe = false;
let reads = 0;
let dialogs = 0;
const startedAt = performance.now();
try {
  await mkdir(sourceRoot);
  const archive = path.join(directory, 'source.tar');
  execFileSync('git', ['archive', '--format=tar', '--output', archive, baseline, 'backend/src/devflow', 'backend/migrations', 'contracts'], { cwd: repository, windowsHide: true });
  execFileSync('tar', ['-xf', archive, '-C', sourceRoot], { windowsHide: true });
  await mkdir(path.join(applicationDirectory, 'devflow'), { recursive: true });
  await mkdir(dataDirectory); await mkdir(project);
  await writeFile(path.join(project, 'original.txt'), 'Original input');
  // Test-owned import composition, with the real interpreter and original CLI.
  await writeFile(path.join(applicationDirectory, 'devflow/__init__.py'),
    `import sys\nsys.path[:0]=[${JSON.stringify(sourceRoot)},${JSON.stringify(path.join(root, '.venv/Lib/site-packages'))}]\n__path__=[${JSON.stringify(source)}]\n`
    + `import importlib.util\n__file__=${JSON.stringify(path.join(source, '__init__.py'))}\n__spec__=importlib.util.spec_from_file_location('devflow',__file__,submodule_search_locations=__path__)\n__loader__=__spec__.loader\n`
    + `def _network_guard(event,args):\n if event=='socket.connect' and args[1][0] not in ('127.0.0.1','::1'):\n  raise AssertionError('UNEXPECTED_OUTBOUND_CONNECTION')\n if event=='socket.getaddrinfo' and args[0] not in (None,'localhost','127.0.0.1','::1'):\n  raise AssertionError('UNEXPECTED_OUTBOUND_LOOKUP')\nsys.addaudithook(_network_guard)\n`
    + `import json,pathlib,traceback\nfrom devflow import bootstrap\n_original=bootstrap.run_desktop\n`
    + `async def _diagnose(*args,**kwargs):\n try:\n  return await _original(*args,**kwargs)\n except Exception as error:\n`
    + `  pathlib.Path(${JSON.stringify(path.join(directory, 'diagnostic.json'))}).write_text(json.dumps({'type':type(error).__name__,'frames':[(pathlib.Path(f.filename).name,f.lineno,f.name) for f in traceback.extract_tb(error.__traceback__)]}))\n  raise\nbootstrap.run_desktop=_diagnose\n`);
  const result = await OwnedBackend.launch({ kind: 'python', executable: interpreter,
    applicationDirectory, dataDirectory, mode: 'readonly_agent' }, {
    protocolVersion: 2, supportedVersions: { api: [2], event: [2], hitl: [1], question: [1], tools: [2], graph: [1] },
    requiredCapabilities: ['desktop.lifecycle', 'desktop.owner_watch', 'desktop-profiles.v1', 'desktop-generation.v1'],
  }, { startupTimeoutMs: 20_000 });
  owner = result.backend;
  assert.equal(result.ok, true, result.ok ? undefined : result.code + ' ' + await readFile(path.join(directory, 'diagnostic.json'), 'utf8').catch(() => 'no runtime diagnostic'));
  const lifecycle = owner.connection;
  assert.equal((await lifecycle.readiness()).phase, 'ready');
  const profiles = lifecycle.createProfilesClient();
  assert.equal(profiles, lifecycle.createProfilesClient());
  assert.ok(lifecycle.listening.capabilities.includes('run.control'));
  assert.ok(!lifecycle.listening.capabilities.includes('run.recover'));
  const instance_id = lifecycle.listening.instance_id;
  assert.deepEqual((await profiles.list({ instance_id, after: '', limit: 50 })).items, []);
  const transport = lifecycle.createBackendTransport();
  const workspace = (await transport.request({ operation: 'createWorkspace', body: { name: 'Original', root: project } })).body;
  const session = (await transport.request({ operation: 'createSession', body: { workspace_id: workspace.id, title: 'Original' } })).body;
  const document = {};
  selection = new GenerationWorkspaceSelection(() => owner.state.rootExit ? null
    : { instanceId: instance_id, document, connection: transport }, () => agent?.invalidate());
  const selected = await selection.select(workspace.id, session.id);
  assert.equal(selected.context.canonicalRoot, workspace.canonical_root);
  assert.equal(Object.hasOwn(selected.context, 'rootIdentity'), false);
  agent = new NativeDesktopAgent(profiles, lifecycle.createGenerationClient(), {
    context: () => selection.current()?.context ?? null, readiness: (signal) => lifecycle.readiness(signal),
    observeRun: async (runId, signal) => (await transport.request({ operation: 'getRun', id: runId }, { signal })).body,
    showMessageBox: async (options) => {
      dialogs += 1;
      assert.ok(options.detail.includes(JSON.stringify(workspace.canonical_root)));
      assert.ok(options.detail.includes('TEST_NATIVE_AGENT_ABSENT'));
      assert.equal(options.defaultId, 0);
      return { response: 0 };
    },
    readCredential: () => { reads += 1; throw new Error('Credential must remain unread'); },
  });
  const mutation = await agent.register({ instance_id, idempotency_key: 'original_config', proposal: {
    config_id: 'original_config', expected_version: null, provider_id: 'openai', endpoint: 'https://EXAMPLE.invalid:443/v1/',
    credential_ref: 'test_absent_reference', model_id: 'test-model', thinking: false, streaming: false,
  } }, 'TEST_NATIVE_AGENT_ABSENT');
  assert.equal(mutation.outcome, 'observed');
  assert.equal(mutation.result.record.provider_binding.endpoint, 'https://example.invalid/v1');
  const item = await agent.prepare('original_config', { instance_id, session_id: session.id, idempotency_key: 'original_run',
    confirmation_scope: selected.context.confirmationScope, request: { text: 'Inspect original.txt', execution_mode: 'controlled_local',
      model: { provider_id: 'openai', model_id: 'test-model', api_profile: 'openai.responses.v1', configuration_ref: 'original_config' },
      budget: { max_model_attempts: 10, max_attempts_per_step: 2, max_total_tokens: 50000, max_output_tokens_per_attempt: 4096,
        max_active_seconds: 600, deadline_seconds: 1200, max_graph_steps: 100 } } });
  assert.equal(typeof item.summary.root_identity, 'string');
  assert.ok(item.summary.root_identity.length > 0);
  assert.equal(item.summary.canonical_root, selected.context.canonicalRoot);
  assert.equal(item.summary.workspace_id, workspace.id);
  assert.equal(item.summary.session_id, session.id);
  assert.equal(selection.current(), selected);
  assert.equal(Object.hasOwn(selected.context, 'rootIdentity'), false);
  assert.deepEqual(await agent.confirm(item.handle), { outcome: 'cancelled' });
  assert.equal(dialogs, 1); assert.equal(reads, 0);
  const revoked = await agent.revokeRun(item.handle, 'original_unused_revoke');
  assert.equal(revoked.state, 'revoked'); assert.equal(revoked.run, null);
  const resolved = await agent.resolve(item.handle);
  assert.equal(resolved.state, 'revoked');
  agent.close();
  const shutdown = await lifecycle.requestShutdown('native_source_exit');
  let evidence = shutdown;
  const deadline = Date.now() + 15_000;
  while (!evidence.safe_to_exit && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 25));
    evidence = await lifecycle.shutdownStatus();
  }
  assert.equal(evidence.safe_to_exit, true);
  assert.equal((await owner.waitForExit(15_000))?.code, 0);
  owner.disposeAfterExit(); safe = true;
  await assert.rejects(profiles.list({ instance_id, after: '', limit: 1 }), { code: 'PROFILE_CLOSED' });
  console.log(JSON.stringify({ verified: ['real_v2_owner_cli', 'empty_registry', 'canonical_profile_env_binding',
    'authenticated_workspace_session_selection', 'prepare_owned_root_identity', 'cancel_default_native_callback',
    'unused_revoke', 'original_resolution', 'safe_exit'], baseline,
    dialogs, credentialReads: reads, elapsedMs: Math.round(performance.now() - startedAt), installed: false, nativeWindow: false, paid: false }));
} finally {
  selection?.close();
  agent?.close();
  if (owner && !safe && !owner.state.rootExit) {
    let evidence = await owner.connection.requestShutdown('native_source_exit');
    const deadline = Date.now() + 20_000;
    while (!evidence.safe_to_exit && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 50)); evidence = await owner.connection.shutdownStatus();
    }
    assert.equal(evidence.safe_to_exit, true, `Unverified cleanup; retained ${directory}`);
    assert.equal((await owner.waitForExit(20_000))?.code, 0);
    owner.disposeAfterExit();
  }
  await rm(directory, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
}
