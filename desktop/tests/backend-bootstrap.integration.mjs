import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtemp, mkdir, readFile, readdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { OwnedBackend } from '../dist/electron/main/backend/ownedBackend.js';

const execute = promisify(execFile);
const offline = process.argv.includes('--download-dependencies') ? [] : ['--offline'];
assert.ok(process.argv.slice(2).every((argument) => argument === '--download-dependencies'));
const root = path.resolve(fileURLToPath(new URL('../../', import.meta.url)));
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-bootstrap-consumer-'));
const applicationDirectory = path.join(temporary, 'application');
const dataDirectory = path.join(temporary, 'data');
const wheelDirectory = path.join(temporary, 'wheels');
const requirements = path.join(temporary, 'requirements.txt');
const owners = [];
const versions = { api: [2], event: [2], hitl: [1], question: [1], tools: [2], graph: [1] };
const negotiation = { supportedVersions: versions, requiredCapabilities: ['desktop.lifecycle', 'projection.read'] };
const run = (program, args) => execute(program, args, { cwd: root, windowsHide: true, timeout: 120_000,
  maxBuffer: 4 * 1024 * 1024, encoding: 'utf8' });

async function shutdown(owner, client, requestId) {
  if (owner.state.rootExit) return;
  let status = await client.requestShutdown(requestId);
  const deadline = Date.now() + 10_000;
  while (!status.safe_to_exit && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 25));
    status = await client.shutdownStatus();
  }
  assert.equal(status.safe_to_exit, true, 'all runtime drain facts must be supplied');
  assert.ok(status.evidence_refs.length);
  const exit = await owner.waitForExit(10_000);
  assert.equal(exit?.code, 0);
  assert.equal(exit.runtimeSafety, 'unverified', 'root exit itself never asserts runtime safety');
  owner.disposeAfterExit();
}

try {
  assert.equal(process.platform, 'win32', 'This consumer check requires the real Windows bootstrap');
  await mkdir(applicationDirectory);
  await mkdir(dataDirectory);
  await mkdir(wheelDirectory);
  const python = (await run(path.join(root, '.venv/Scripts/python.exe'),
    ['-I', '-c', 'import sys; print(sys._base_executable)'])).stdout.trim();
  assert.ok(path.isAbsolute(python));
  // uv supplies the dependency solver, lock reader and wheel installer; no sys.path shim is used.
  await run('uv', ['export', '--locked', '--extra', 'agent', '--no-dev', '--no-emit-project',
    '--format', 'requirements-txt', '--output-file', requirements]);
  await run('uv', ['build', '--offline', '--wheel', '--out-dir', wheelDirectory]);
  await run('uv', ['pip', 'install', ...offline, '--python', python, '--target', applicationDirectory,
    '--require-hashes', '--requirements', requirements]);
  const wheels = (await readdir(wheelDirectory)).filter((name) => name.endsWith('.whl'));
  assert.equal(wheels.length, 1);
  const wheel = path.join(wheelDirectory, wheels[0]);
  await run('uv', ['pip', 'install', '--offline', '--python', python, '--target', applicationDirectory, '--no-deps', wheel]);
  const target = { kind: 'python', executable: python, applicationDirectory, dataDirectory };

  const launched = await OwnedBackend.launch(target, negotiation, { startupTimeoutMs: 20_000 });
  assert.equal(launched.ok, true, launched.ok ? undefined : launched.code);
  const owner = launched.backend;
  const client = owner.connection;
  owners.push({ owner, client, requestId: 'integration_exit_one' });
  assert.equal(owner.state.phase, 'listening');
  assert.deepEqual(client.listening.capabilities, ['desktop.lifecycle', 'projection.read', 'run.observe', 'workbench.read', 'workbench.create']);
  assert.equal((await client.readiness()).phase, 'ready');
  await assert.rejects(client.readProjection({ run_id: 'missing_run', artifact_id: 'missing_projection',
    sha256: 'a'.repeat(64), offset: 0, limit: 1 }), { code: 'NOT_FOUND' });

  const duplicate = await OwnedBackend.launch(target, negotiation, { startupTimeoutMs: 10_000 });
  assert.equal(duplicate.ok, false, 'the data directory must have one actual owner');
  assert.equal(duplicate.cleanup, 'root_exit_observed');
  assert.equal(duplicate.backend.state.rootExit?.code, 1);
  duplicate.backend.disposeAfterExit();
  assert.equal((await client.readiness()).phase, 'ready');
  await shutdown(owner, client, 'integration_exit_one');

  const restarted = await OwnedBackend.launch(target, { ...negotiation,
    requiredCapabilities: [...negotiation.requiredCapabilities, 'run.control'] }, { startupTimeoutMs: 20_000 });
  assert.equal(restarted.ok, true, restarted.ok ? undefined : restarted.code);
  const second = restarted.backend;
  const secondClient = second.connection;
  owners.push({ owner: second, client: secondClient, requestId: 'integration_exit_two' });
  assert.notEqual(secondClient.listening.instance_id, client.listening.instance_id);
  assert.equal(secondClient.listening.compatible, false);
  const unready = await secondClient.readiness();
  assert.equal(unready.admission_open, false);
  assert.equal(unready.reason_code, 'PROTOCOL_INCOMPATIBLE');
  assert.throws(() => secondClient.createBackendTransport(), { code: 'PROTOCOL_INCOMPATIBLE' });
  await shutdown(second, secondClient, 'integration_exit_two');
  console.log(JSON.stringify({ verified: ['real_wheel_fixed_command', 'private_handshake_eof', 'readiness',
    'projection_authorization', 'single_instance', 'safe_evidence_then_root_exit', 'restart', 'capability_refusal'],
    wheel_sha256: createHash('sha256').update(await readFile(wheel)).digest('hex'),
    lock_sha256: createHash('sha256').update(await readFile(path.join(root, 'uv.lock'))).digest('hex') }));
} finally {
  const cleanup = await Promise.allSettled(owners.map(({ owner, client, requestId }) => shutdown(owner, client, requestId)));
  const incomplete = cleanup.some((result) => result.status === 'rejected') || owners.some(({ owner }) => !owner.state.rootExit);
  if (incomplete) throw new Error(`Backend cleanup is unverified; retained evidence directory: ${temporary}`);
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  assert.ok(path.basename(temporary).startsWith('devflow-bootstrap-consumer-'));
  await rm(temporary, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
