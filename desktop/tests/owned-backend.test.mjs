import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { getEventListeners } from 'node:events';
import { cp, mkdtemp, mkdir, readFile, readdir, realpath, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { OwnedBackend, resolveTrustedBackendTarget } from '../dist/electron/main/backend/ownedBackend.js';

const root = fileURLToPath(new URL('../../', import.meta.url));
const candidate = process.env.DEVFLOW_TEST_VENV_PYTHON ?? path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? execFileSync(candidate,
  ['-c', 'import sys; print(sys._base_executable)'], { encoding: 'utf8' }).trim();
const negotiation = { supportedVersions: { api: [2], event: [2], hitl: [1], question: [1], tools: [2], graph: [1] },
  requiredCapabilities: ['run.control'] };
const fixtureProgram = String.raw`
import hashlib,hmac,json,os,pathlib,struct,sys,time
mode=pathlib.Path('mode.txt').read_text()
if mode=='early_exit':sys.exit(17)
header=sys.stdin.buffer.read(4)
length=struct.unpack('>I',header)[0]
request=json.loads(sys.stdin.buffer.read(length).decode('utf-8'))
assert sys.stdin.buffer.read()==b''
data=pathlib.Path(sys.argv[sys.argv.index('--data-dir')+1])
observed={'argv':sys.argv[1:],'cwd':os.getcwd(),'environment_keys':list(os.environ),
 'user_site_disabled':os.environ.get('PYTHONNOUSERSITE')=='1',
 'bytecode_disabled':os.environ.get('PYTHONDONTWRITEBYTECODE')=='1',
 'token_in_argv':any(request['token'] in value for value in sys.argv),
 'token_in_environment':any(request['token'] in value for value in os.environ.values())}
(data/'observed.json').write_text(json.dumps(observed))
if mode=='hang':time.sleep(10);sys.exit(19)
response={'protocol_version':1,'launch_id':request['launch_id'],'instance_id':'fixture_instance',
 'host':'127.0.0.1','port':23456,'phase':'listening',
 'versions':{key:values[0] for key,values in request['supported_versions'].items()},
 'capabilities':['run.control'],'compatible':True}
encoded=json.dumps(response,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf-8')
response['proof']=hmac.new(bytes.fromhex(request['token']),b'devflow-desktop-listening-v1'+bytes([0])+encoded,hashlib.sha256).hexdigest()
if mode=='bad_proof':response['proof']='0'*64
payload=json.dumps(response,separators=(',',':')).encode('utf-8')
sys.stdout.buffer.write(struct.pack('>I',len(payload))+payload)
sys.stdout.buffer.flush()
os.close(1)
if mode=='stderr_flood':
 sys.stderr.buffer.write(b'SECRET_STDERR_VALUE'+request['token'].encode('ascii')+bytes([255])+b'x'*1048576)
 sys.stderr.buffer.flush()
time.sleep(0.5)
os._exit(23 if mode=='abnormal_exit' else 0)
`;

async function fixture(t, mode = 'normal') {
  assert.ok(existsSync(python), 'A real Python executable is required');
  const directory = await mkdtemp(path.join(os.tmpdir(), 'devflow-owned-backend-'));
  const applicationDirectory = path.join(directory, 'trusted application');
  const dataDirectory = path.join(directory, 'data with spaces & literal');
  await mkdir(path.join(applicationDirectory, 'devflow'), { recursive: true });
  await mkdir(dataDirectory);
  await writeFile(path.join(applicationDirectory, 'mode.txt'), mode);
  await writeFile(path.join(applicationDirectory, 'devflow/__init__.py'), '');
  await writeFile(path.join(applicationDirectory, 'devflow/__main__.py'), fixtureProgram);
  let backend;
  t.after(async () => {
    if (backend) {
      const exit = await backend.waitForExit(15_000);
      assert.ok(exit, 'fixture root must exit before cleanup');
      backend.disposeAfterExit();
    }
    await rm(directory, { recursive: true, force: true });
  });
  return {
    target: { kind: 'python', executable: python, applicationDirectory, dataDirectory },
    async launch(options = {}) {
      const result = await OwnedBackend.launch(this.target, negotiation, options);
      backend = result.backend;
      return result;
    },
  };
}

async function until(predicate) {
  const deadline = Date.now() + 5000;
  while (!predicate()) {
    assert.ok(Date.now() < deadline, 'condition timed out');
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
}

test('trusted target resolution emits only the agreed Python or packaged argument forms', async (t) => {
  const sample = await fixture(t);
  const plan = await resolveTrustedBackendTarget(sample.target);
  assert.deepEqual(plan.arguments, ['-m', 'devflow', '--desktop', '--data-dir', await realpath(sample.target.dataDirectory)]);
  assert.equal(plan.executable, await realpath(python));
  assert.equal(plan.cwd, await realpath(sample.target.applicationDirectory));
  assert.ok(Object.isFrozen(plan.arguments));
  const packaged = await resolveTrustedBackendTarget({ ...sample.target, kind: 'packaged' });
  assert.deepEqual(packaged.arguments, ['--desktop', '--data-dir', await realpath(sample.target.dataDirectory)]);
  const agent = await resolveTrustedBackendTarget({ ...sample.target, mode: 'readonly_agent' });
  assert.deepEqual(agent.arguments, [...plan.arguments, '--desktop-readonly-agent']);
  assert.equal(agent.mode, 'readonly_agent');
  await assert.rejects(OwnedBackend.launch({ ...sample.target, mode: 'readonly_agent' }, negotiation),
    { code: 'BACKEND_AGENT_NEGOTIATION_REQUIRED' });
  const logical = await resolveTrustedBackendTarget({ ...sample.target, mode: 'logical_agent' });
  assert.deepEqual(logical.arguments, [...plan.arguments, '--desktop-logical-agent']);
  assert.equal(logical.mode, 'logical_agent');
  const tools = await resolveTrustedBackendTarget({ ...sample.target, mode: 'logical_tools_agent' });
  assert.deepEqual(tools.arguments, [...plan.arguments, '--desktop-logical-tools-agent']);
  assert.equal(tools.mode, 'logical_tools_agent');
  const compaction = await resolveTrustedBackendTarget({ ...sample.target, mode: 'compaction_agent' });
  assert.deepEqual(compaction.arguments, [...plan.arguments, '--desktop-compaction-agent']);
  await assert.rejects(OwnedBackend.launch({ ...sample.target, mode: 'compaction_agent' }, { ...negotiation,
    protocolVersion: 2, requiredCapabilities: ['desktop-profiles.v3', 'desktop-generation.v2', 'desktop-generation.v3', 'logical-observation.v2', 'run.control'] }),
  { code: 'BACKEND_AGENT_NEGOTIATION_REQUIRED' });
  for (const missing of ['desktop-profiles.v3', 'desktop-generation.v2', 'desktop-generation.v3', 'logical-observation.v2', 'run.control']) {
    await assert.rejects(OwnedBackend.launch({ ...sample.target, mode: 'logical_tools_agent' }, { ...negotiation,
      protocolVersion: 2, requiredCapabilities: ['desktop-profiles.v3', 'desktop-generation.v2', 'desktop-generation.v3', 'logical-observation.v2', 'run.control']
        .filter((value) => value !== missing) }), { code: 'BACKEND_AGENT_NEGOTIATION_REQUIRED' });
  }
  const logicalCapabilities = ['desktop-profiles.v2', 'desktop-generation.v2', 'desktop-generation.v3', 'logical-observation.v1', 'run.control'];
  for (const missing of logicalCapabilities) {
    await assert.rejects(OwnedBackend.launch({ ...sample.target, mode: 'logical_agent' }, { ...negotiation,
      protocolVersion: 2, requiredCapabilities: logicalCapabilities.filter((value) => value !== missing) }),
    { code: 'BACKEND_AGENT_NEGOTIATION_REQUIRED' });
  }
  await assert.rejects(OwnedBackend.launch({ ...sample.target, mode: 'logical_agent' }, { ...negotiation,
    protocolVersion: 1, requiredCapabilities: logicalCapabilities }), { code: 'BACKEND_AGENT_NEGOTIATION_REQUIRED' });
});

test('target fields cannot add executable arguments, shell flags or relative paths', async (t) => {
  const sample = await fixture(t);
  for (const value of [{ ...sample.target, args: ['-c', 'bad'] }, { ...sample.target, executable: 'python' },
    { ...sample.target, dataDirectory: '.' }, { ...sample.target, kind: 'shell' }, { ...sample.target, shell: true },
    { ...sample.target, mode: 'arbitrary' }, { ...sample.target, mode: undefined }]) {
    await assert.rejects(resolveTrustedBackendTarget(value), { code: 'BACKEND_TARGET_INVALID' });
  }
  await assert.rejects(resolveTrustedBackendTarget({ ...sample.target, executable: path.join(sample.target.applicationDirectory, 'missing.exe') }),
    { code: 'BACKEND_TARGET_UNAVAILABLE' });
  let invoked = false;
  await assert.rejects(resolveTrustedBackendTarget({ ...sample.target, get executable() { invoked = true; return python; } }),
    { code: 'BACKEND_TARGET_INVALID' });
  assert.equal(invoked, false);
});

test('an OS spawn failure is retained without inventing an exit code', async (t) => {
  const sample = await fixture(t);
  const invalid = path.join(sample.target.applicationDirectory, 'invalid-program.exe');
  await writeFile(invalid, 'not an executable');
  sample.target.executable = invalid;
  sample.target.kind = 'packaged';
  let result;
  try { result = await sample.launch(); }
  catch (error) { assert.equal(error.code, 'BACKEND_SPAWN_FAILED'); return; }
  assert.equal(result.ok, false);
  assert.equal(result.code, 'BACKEND_SPAWN_FAILED');
  assert.equal(result.backend.state.rootExit.observation, 'spawn_failed');
  assert.equal(result.backend.state.rootExit.code, null);
  assert.equal(result.backend.state.rootExit.runtimeSafety, 'unverified');
});

test('real venv redirector is rejected before any startup token reaches its backend module', async (t) => {
  const sample = await fixture(t);
  sample.target.executable = candidate;
  const names = JSON.parse(execFileSync(candidate, ['-I', '-c',
    'import json,sys;print(json.dumps([sys.executable,sys._base_executable]))'], { encoding: 'utf8' }));
  assert.notEqual((await realpath(names[0])).toLowerCase(), (await realpath(names[1])).toLowerCase(), 'fixture requires a real redirector');
  await assert.rejects(sample.launch(), (error) => error.code === 'BACKEND_PYTHON_REDIRECTOR_UNSUPPORTED'
    && error.rootExit?.observation === 'exit' && error.rootExit.code === 0 && error.rootExit.runtimeSafety === 'unverified');
  assert.equal(existsSync(path.join(sample.target.dataDirectory, 'observed.json')), false);
});

test('identity probe deadline cleans its own process and never creates the backend startup document', async (t) => {
  const sample = await fixture(t);
  await assert.rejects(sample.launch({ probeTimeoutMs: 1 }), (error) => error.code === 'BACKEND_PYTHON_PROBE_TIMEOUT'
    && error.rootExit?.scope === 'backend_process_only' && error.rootExit.runtimeSafety === 'unverified');
  assert.equal(existsSync(path.join(sample.target.dataDirectory, 'observed.json')), false);
});

test('isolated identity probe and backend launch create no bytecode in the Python installation', async (t) => {
  const sample = await fixture(t);
  const installation = path.join(path.dirname(sample.target.applicationDirectory), 'private Python');
  const source = path.dirname(await realpath(python));
  await cp(source, installation, { recursive: true, errorOnExist: true, force: false, filter: (entry) => {
    const parts = path.relative(source, entry).split(path.sep);
    return !parts.includes('__pycache__') && !parts.includes('site-packages') && !entry.endsWith('.pyc');
  } });
  sample.target.executable = path.join(installation, path.basename(python));
  const before = (await readdir(installation, { recursive: true })).sort();
  const result = await sample.launch();
  assert.equal(result.ok, true);
  assert.equal((await result.backend.waitForExit(5000)).code, 0);
  const after = (await readdir(installation, { recursive: true })).sort();
  assert.deepEqual(after.filter((name) => name.includes('__pycache__') || name.endsWith('.pyc')), []);
  assert.deepEqual(after, before);
  assert.equal((await readdir(sample.target.applicationDirectory, { recursive: true })).some((name) => name.endsWith('.pyc')), false);
});

test('real Python starts through fixed arguments and private pipes with no token in argv/environment', async (t) => {
  const sample = await fixture(t);
  const previous = process.env.PYTHONPATH;
  process.env.PYTHONPATH = 'SHOULD_NOT_BE_INHERITED';
  let result;
  try { result = await sample.launch(); }
  finally { if (previous === undefined) delete process.env.PYTHONPATH; else process.env.PYTHONPATH = previous; }
  assert.equal(result.ok, true);
  assert.equal(result.backend.state.phase, 'listening');
  assert.equal(result.backend.connection.listening.instance_id, 'fixture_instance');
  const observation = JSON.parse(await readFile(path.join(sample.target.dataDirectory, 'observed.json'), 'utf8'));
  assert.deepEqual(observation.argv, ['--desktop', '--data-dir', await realpath(sample.target.dataDirectory)]);
  assert.equal(observation.token_in_argv, false);
  assert.equal(observation.token_in_environment, false);
  assert.ok(!observation.environment_keys.some((name) => name.toLowerCase() === 'pythonpath'));
  assert.equal(observation.user_site_disabled, true);
  assert.equal(observation.bytecode_disabled, true);
  assert.equal(result.backend.state.rootExit, null);
  assert.throws(() => result.backend.disposeAfterExit(), { code: 'BACKEND_STILL_RUNNING' });
  assert.equal(await result.backend.waitForExit(1), null);
  const exit = await result.backend.waitForExit(5000);
  assert.equal(exit.code, 0);
  assert.equal(exit.scope, 'backend_process_only');
  assert.equal(exit.runtimeSafety, 'unverified');
  assert.throws(() => result.backend.connection, { code: 'BACKEND_NOT_LISTENING' });
});

test('pre-retained exit evidence captures a child that fails before handshake', async (t) => {
  const sample = await fixture(t, 'early_exit');
  const result = await sample.launch();
  assert.equal(result.ok, false);
  assert.equal(result.cleanup, 'root_exit_observed');
  assert.equal(result.backend.state.rootExit.code, 17);
  assert.equal(result.backend.state.rootExit.runtimeSafety, 'unverified');
  assert.throws(() => result.backend.connection, { code: 'BACKEND_NOT_LISTENING' });
});

test('invalid proof fails startup and cleans only the retained root process', async (t) => {
  const sample = await fixture(t, 'bad_proof');
  const result = await sample.launch();
  assert.equal(result.ok, false);
  assert.equal(result.code, 'HANDSHAKE_BINDING_MISMATCH');
  assert.equal(result.cleanup, 'root_exit_observed');
  assert.equal(result.backend.state.rootExit.scope, 'backend_process_only');
});

test('startup timeout does not claim runtime safety after terminating the failed launch', async (t) => {
  const sample = await fixture(t, 'hang');
  const result = await sample.launch({ startupTimeoutMs: 250, cleanupTimeoutMs: 5000 });
  assert.equal(result.ok, false);
  assert.equal(result.code, 'BACKEND_STARTUP_TIMEOUT');
  assert.equal(result.cleanup, 'root_exit_observed');
  assert.equal(result.backend.state.rootExit.runtimeSafety, 'unverified');
});

test('caller cancellation after the child receives startup secrets cleans the launch and listener', async (t) => {
  const sample = await fixture(t, 'hang');
  const controller = new AbortController();
  const pending = sample.launch({ signal: controller.signal });
  await until(() => existsSync(path.join(sample.target.dataDirectory, 'observed.json')));
  controller.abort();
  const result = await pending;
  assert.equal(result.ok, false);
  assert.equal(result.code, 'BACKEND_STARTUP_CANCELLED');
  assert.equal(result.cleanup, 'root_exit_observed');
  assert.equal(getEventListeners(controller.signal, 'abort').length, 0);
});

test('stderr is drained with bounded counters and never exposes raw text or secret bytes', async (t) => {
  const sample = await fixture(t, 'stderr_flood');
  const result = await sample.launch({ stderrByteLimit: 1024 });
  assert.equal(result.ok, true);
  await result.backend.waitForExit(5000);
  assert.deepEqual(result.backend.state.stderr, { countedBytes: 1024, limitReached: true });
  assert.ok(!JSON.stringify(result.backend.state).includes('SECRET_STDERR_VALUE'));
  assert.ok(!JSON.stringify(result.backend).includes('SECRET_STDERR_VALUE'));
});

test('an unexpected established-child exit closes authentication and reports only root evidence', async (t) => {
  const sample = await fixture(t, 'abnormal_exit');
  const result = await sample.launch();
  assert.equal(result.ok, true);
  const connection = result.backend.connection;
  const states = [];
  result.backend.subscribe((state) => states.push(state));
  const exit = await result.backend.waitForExit(5000);
  assert.equal(exit.code, 23);
  assert.equal(result.backend.state.phase, 'exited');
  assert.equal(result.backend.state.startupError, null);
  assert.equal(states.at(-1).rootExit.runtimeSafety, 'unverified');
  await assert.rejects(connection.readiness(), { code: 'LIFECYCLE_CLOSED' });
});

test('bounded exit waits release abort listeners and timed-out wait slots', async (t) => {
  const sample = await fixture(t);
  const result = await sample.launch();
  assert.equal(result.ok, true);
  const controller = new AbortController();
  const pending = result.backend.waitForExit(5000, controller.signal);
  controller.abort();
  await assert.rejects(pending, { code: 'BACKEND_WAIT_CANCELLED' });
  assert.equal(getEventListeners(controller.signal, 'abort').length, 0);
  for (let i = 0; i < 40; i += 1) await result.backend.waitForExit(1);
  assert.ok(await result.backend.waitForExit(5000));
});

test('pre-cancelled launches and invalid bounds do not create a process', async (t) => {
  const sample = await fixture(t);
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(sample.launch({ signal: controller.signal }), { code: 'BACKEND_STARTUP_CANCELLED' });
  for (const options of [{ startupTimeoutMs: 0 }, { cleanupTimeoutMs: 30001 }, { stderrByteLimit: Infinity },
    { requestTimeoutMs: -1 }, { probeTimeoutMs: 30001 }]) {
    await assert.rejects(sample.launch(options), RangeError);
  }
  assert.equal(existsSync(path.join(sample.target.dataDirectory, 'observed.json')), false);
});
