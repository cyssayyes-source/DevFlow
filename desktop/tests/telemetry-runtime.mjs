import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { cp, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { resolveTrustedBackendTarget } from '../dist/electron/main/backend/ownedBackend.js';

const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const repository = path.dirname(desktop);
const reference = process.argv[2];
assert.equal(process.platform, 'win32');
assert.equal(process.argv.length, 3);
assert.match(reference, /^[a-f0-9]{7,40}$/);
const execute = promisify(execFile);
const options = { cwd: repository, windowsHide: true, timeout: 20_000,
  maxBuffer: 1024 * 1024, encoding: 'utf8' };
const hash = (bytes) => createHash('sha256').update(bytes).digest('hex');
const runtime = path.join(desktop, '.backend-runtime');
const executable = path.join(runtime, 'python/python.exe');
const manifestBytes = await readFile(path.join(runtime, 'build.json'));
const manifest = JSON.parse(manifestBytes);
assert.equal(manifest.owner, 'devflow-desktop-runtime');
assert.equal(hash(await readFile(executable)), manifest.python_sha256);
const commit = (await execute('git', ['rev-parse', '--verify', `${reference}^{commit}`], options)).stdout.trim();
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-telemetry-runtime-'));
const sources = {};
try {
  const application = path.join(temporary, 'application');
  const data = path.join(temporary, 'data');
  await mkdir(data);
  for (const source of ['__init__.py', 'runtime/ports/telemetry.py', 'runtime/telemetry.py',
    'integrations/telemetry/sdk.py', 'integrations/telemetry/worker.py']) {
    const bytes = (await execute('git', ['show', `${commit}:backend/src/devflow/${source}`],
      { ...options, encoding: 'buffer' })).stdout;
    const target = path.join(application, 'devflow', source);
    await mkdir(path.dirname(target), { recursive: true });
    await writeFile(target, bytes);
    sources[source] = hash(bytes);
  }
  await cp(path.join(desktop, 'tests/telemetry-runtime-probe.py'), path.join(application, 'devflow/__main__.py'));
  const plan = await resolveTrustedBackendTarget({ kind: 'python', executable,
    applicationDirectory: application, dataDirectory: data });
  assert.deepEqual(plan.arguments, ['-m', 'devflow', '--desktop', '--data-dir', data]);
  const environment = {};
  for (const name of ['SystemRoot', 'WINDIR', 'TEMP', 'TMP', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA']) {
    if (process.env[name]) environment[name] = process.env[name];
  }
  environment.PYTHONNOUSERSITE = '1';
  environment.PYTHONDONTWRITEBYTECODE = '1';
  const result = await execute(plan.executable, [...plan.arguments], { ...options, cwd: plan.cwd, env: environment });
  assert.equal(result.stderr, '');
  const facts = JSON.parse(result.stdout);
  assert.equal(path.resolve(facts.executable), path.resolve(executable));
  assert.equal(facts.default_spawned, false);
  assert.equal(facts.sdk_installed, false);
  assert.equal(facts.original_worker_exited, true);
  assert.equal(facts.missing_sdk.closed, true);
  assert.equal(facts.missing_sdk.failed, 1);
  assert.equal(hash(await readFile(path.join(runtime, 'build.json'))), hash(manifestBytes));
  assert.equal(hash(await readFile(executable)), manifest.python_sha256);
  console.log(JSON.stringify({ commit, interpreter_sha256: manifest.python_sha256, sources, facts }, null, 2));
} catch (error) {
  if (error.stdout) process.stderr.write(error.stdout);
  if (error.stderr) process.stderr.write(error.stderr);
  throw error;
} finally {
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  assert.ok(path.basename(temporary).startsWith('devflow-telemetry-runtime-'));
  await rm(temporary, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
