import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ApplicationBackend } from '../dist/electron/main/backend/applicationBackend.js';

const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const installation = path.join(process.env.DEVFLOW_TEST_APPLICATION ?? desktop, '.backend-runtime');
const temporaryRoot = path.join(desktop, '.test-tmp');
await mkdir(temporaryRoot, { recursive: true });
const directory = await mkdtemp(path.join(temporaryRoot, 'application-backend-'));
const backend = new ApplicationBackend(installation, path.join(directory, 'actual-data'), { shutdownWaitMs: 6500 });
let cleaned = false;
let locker;
let lockExit;
try {
  const first = backend.start();
  assert.equal(backend.start(), first);
  assert.equal(backend.state.phase, 'starting');
  assert.equal(backend.observationTransport(), undefined);
  assert.equal(backend.workbenchTransport(false), undefined);
  await first;
  assert.equal(backend.state.phase, 'ready', backend.state.code);
  assert.deepEqual(backend.state.capabilities, ['desktop.lifecycle', 'projection.read', 'run.observe', 'workbench.read', 'workbench.create', 'artifacts.read', 'memory.v1', 'memory-candidates.v1', 'desktop.owner_watch']);
  assert.ok(Number.isSafeInteger(backend.state.startupElapsedMs) && backend.state.startupElapsedMs >= 0);
  const startupElapsedMs = backend.state.startupElapsedMs;
  assert.ok(backend.observationTransport());
  assert.ok(backend.artifactTransport(), 'negotiated artifacts.read capability enables artifact reads');
  assert.equal(backend.validationTransport(), undefined, 'run.observe does not grant validation.read');
  assert.equal(backend.controlTransport(), undefined, 'run.observe does not grant run.control');
  await assert.rejects(backend.controlReadiness(new AbortController().signal), { code: 'CONTROL_UNAVAILABLE' });
  assert.equal(backend.workbenchTransport(false), backend.observationTransport());
  assert.equal(backend.workbenchTransport(true), backend.observationTransport());
  assert.ok(Object.isFrozen(backend.state));
  assert.ok(!JSON.stringify(backend.state).includes(directory));
  assert.equal((await backend.status()).health, 'healthy');
  assert.equal(backend.state.startupElapsedMs, startupElapsedMs, 'startup duration remains the first-ready measurement');
  const program = 'import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute("BEGIN IMMEDIATE")\nprint("locked",flush=True)\nsys.stdin.buffer.read()\nc.rollback();c.close()';
  locker = spawn(path.join(installation, 'python/python.exe'), ['-I', '-c', program,
    path.join(directory, 'actual-data/business.sqlite3')], { windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
  lockExit = once(locker, 'exit');
  locker.stderr.resume();
  const locked = await Promise.race([once(locker.stdout, 'data'), lockExit.then(() => { throw new Error('Lock fixture failed'); })]);
  assert.equal(locked[0].toString().trim(), 'locked');
  const stopping = backend.cancelAndExit();
  assert.equal(backend.cancelAndExit(), stopping);
  assert.equal(await stopping, false, 'storage contention cannot become safe exit');
  assert.equal(backend.state.code, 'SHUTDOWN_WAIT_TIMEOUT');
  assert.equal(backend.observationTransport(), undefined);
  assert.equal(backend.workbenchTransport(false), undefined);
  assert.equal(backend.workbenchTransport(true), undefined);
  assert.ok(backend.state.shutdown.pendingDrain.length > 0);
  locker.stdin.end();
  assert.equal((await lockExit)[0], 0);
  assert.equal(await backend.cancelAndExit(), true, backend.state.code);
  assert.equal(backend.state.phase, 'stopped');
  assert.deepEqual(backend.state.shutdown, { activeRuns: 0, pendingDrain: [] });
  assert.equal(await backend.cancelAndExit(), true);

  const absent = new ApplicationBackend(path.join(directory, 'absent'), path.join(directory, 'unused-data'));
  await absent.start();
  assert.equal(absent.state.code, 'BACKEND_NOT_INSTALLED');
  assert.equal(await absent.cancelAndExit(), true);

  const invalidRoot = path.join(directory, 'invalid');
  await mkdir(invalidRoot);
  await writeFile(path.join(invalidRoot, 'build.json'), '{"owner":"foreign","format":1}');
  const invalid = new ApplicationBackend(invalidRoot, path.join(directory, 'invalid-data'));
  await invalid.start();
  assert.equal(invalid.state.code, 'BACKEND_INSTALLATION_INVALID');
  assert.equal(await invalid.cancelAndExit(), true);
  cleaned = true;
  const build = JSON.parse(await readFile(path.join(installation, 'build.json'), 'utf8'));
  console.log(JSON.stringify({ verified: ['relocated_interpreter', 'installed_wheel', 'coalesced_start_and_stop',
    'readiness', 'storage_failure_retains_drain', 'explicit_shutdown_retry', 'full_shutdown_evidence',
    'missing_installation', 'invalid_installation'], build }));
} finally {
  if (locker && locker.exitCode === null && locker.signalCode === null) {
    locker.stdin.end();
    await lockExit;
  }
  if (!cleaned && !await backend.cancelAndExit()) throw new Error(`Unverified backend cleanup; retained ${directory}`);
  assert.equal(path.dirname(directory), temporaryRoot);
  assert.ok(path.basename(directory).startsWith('application-backend-'));
  await rm(directory, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
