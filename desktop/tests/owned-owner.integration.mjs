import assert from 'node:assert/strict';
import childProcess, { execFileSync, spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, mkdir, readFile, rm } from 'node:fs/promises';
import { createRequire, syncBuiltinESMExports } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const filename = fileURLToPath(import.meta.url);
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const runtime = path.join(desktop, '.backend-runtime');
const python = path.join(runtime, 'python/python.exe');
const require = createRequire(import.meta.url);
const negotiation = { protocolVersion: 2, supportedVersions: { api: [2], event: [2], hitl: [1], question: [1], tools: [2], graph: [1] },
  requiredCapabilities: ['desktop.lifecycle', 'projection.read', 'desktop.owner_watch'] };
const originalSpawn = childProcess.spawn;
let originalChild;
// Capture only the actual launcher-created child. No process/pipe injection exists in production.
childProcess.spawn = function (file, args, options) {
  const child = originalSpawn(file, args, options);
  if (args?.includes('--desktop') && args.includes('--owner-fd')) originalChild = child;
  return child;
};
syncBuiltinESMExports();
const { OwnedBackend } = await import('../dist/electron/main/backend/ownedBackend.js');
const processIdentity = String.raw`
import ctypes,sys
from ctypes import wintypes as w
k=ctypes.WinDLL('kernel32',use_last_error=True)
k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
k.GetProcessTimes.argtypes=[w.HANDLE,*([ctypes.POINTER(w.FILETIME)]*4)];k.GetProcessTimes.restype=w.BOOL
k.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD];k.WaitForSingleObject.restype=w.DWORD
k.CloseHandle.argtypes=[w.HANDLE]
h=k.OpenProcess(0x100000|0x1000,False,int(sys.argv[1]));assert h
try:
 times=[w.FILETIME() for _ in range(4)]
 assert k.GetProcessTimes(h,*(ctypes.byref(t) for t in times))
 created=(times[0].dwHighDateTime<<32)|times[0].dwLowDateTime
 if len(sys.argv)==2: print(created,flush=True)
 else:
  assert str(created)==sys.argv[2]
  print('watching',flush=True)
  assert k.WaitForSingleObject(h,12000)==0
finally:k.CloseHandle(h)
`;
async function launch(directory) {
  await mkdir(directory, { recursive: true });
  const result = await OwnedBackend.launch({ kind: 'python', executable: python,
    applicationDirectory: path.join(runtime, 'application'), dataDirectory: directory }, negotiation, { startupTimeoutMs: 20_000 });
  assert.equal(result.ok, true, result.ok ? undefined : result.code);
  const owner = result.backend;
  assert.equal(owner.connection.listening.protocol_version, 2);
  assert.equal(owner.connection.listening.owner_watch.verified, true);
  assert.equal((await owner.connection.readiness()).phase, 'ready');
  assert.deepEqual(originalChild.spawnargs.slice(-2), ['--owner-fd', '3']);
  assert.equal(originalChild.stdio[3].destroyed, false);
  return { owner, child: originalChild };
}
async function normalStop(owner, id) {
  const client = owner.connection;
  let result = await client.requestShutdown(id);
  const deadline = Date.now() + 10_000;
  while (!result.safe_to_exit && Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 25));
    result = await client.shutdownStatus();
  }
  assert.equal(result.safe_to_exit, true);
  assert.equal((await owner.waitForExit(10_000))?.code, 0);
  owner.disposeAfterExit();
}
function line(stream, exit) {
  return new Promise((resolve, reject) => {
    let text = '';
    let settled = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer); stream.off('data', data); stream.off('error', failure);
      if (error) reject(error); else resolve(value);
    };
    const failure = () => finish(new Error('Fixture output failed'));
    const data = (chunk) => {
      text += chunk.toString('utf8');
      if (text.length > 4096) return failure();
      let end;
      while ((end = text.indexOf('\n')) >= 0) {
        const value = text.slice(0, end).trim();
        text = text.slice(end + 1);
        if (value) { finish(null, value); return; }
      }
    };
    const timer = setTimeout(failure, 25_000);
    stream.on('data', data); stream.on('error', failure);
    void exit.then(failure);
  });
}

if (process.argv[2] === '--owner-parent') {
  const { owner, child } = await launch(process.argv[3]);
  const creation = execFileSync(python, ['-I', '-c', processIdentity, String(child.pid)], { encoding: 'utf8', windowsHide: true }).trim();
  console.log(JSON.stringify({ pid: child.pid, creation, node: process.version, uv: process.versions.uv,
    electron: process.versions.electron ?? null }));
  const result = await owner.waitForExit(60_000);
  assert.ok(result);
} else {
  assert.equal(process.platform, 'win32');
  const directory = await mkdtemp(path.join(tmpdir(), 'devflow-owned-owner-'));
  const launched = [];
  const parentFacts = [];
  let parent;
  let parentExit;
  let observer;
  let observerExit;
  try {
    for (const mode of ['eof', 'payload']) {
      const data = path.join(directory, mode);
      const current = await launch(data);
      launched.push(current);
      if (mode === 'eof') current.child.stdio[3].destroy();
      else current.child.stdio[3].write(Buffer.from([1]));
      const exit = await current.owner.waitForExit(10_000);
      assert.equal(exit?.code, 0);
      assert.equal(exit.runtimeSafety, 'unverified');
      const evidence = JSON.parse(execFileSync(python, ['-I', '-c',
        'import json,sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);rows=c.execute("SELECT request_id,document FROM backend_lifecycle_evidence WHERE kind=\'shutdown\'").fetchall();print(json.dumps(rows));c.close()',
        path.join(data, 'business.sqlite3')], { encoding: 'utf8', windowsHide: true }));
      assert.equal(evidence.length, 1);
      assert.ok(evidence[0][0].startsWith('owner_'));
      assert.equal(JSON.parse(evidence[0][1]).processes_stopped, true);
      current.owner.disposeAfterExit();
      const next = await launch(data);
      launched.push(next);
      await normalStop(next.owner, `restart_after_${mode}`);
    }
    for (const [kind, executable] of [['node', process.execPath], ['electron', require('electron')]]) {
      const data = path.join(directory, kind);
      const env = { ...process.env };
      delete env.ELECTRON_RUN_AS_NODE;
      parent = spawn(executable, [filename, '--owner-parent', data], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'], env });
      parentExit = once(parent, 'exit');
      parent.stderr.resume();
      const identity = JSON.parse(await line(parent.stdout, parentExit));
      observer = spawn(python, ['-I', '-c', processIdentity, String(identity.pid), identity.creation], {
        windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
      observerExit = once(observer, 'exit');
      observer.stderr.resume();
      assert.equal(await line(observer.stdout, observerExit), 'watching');
      assert.equal(parent.kill(), true);
      await parentExit;
      assert.equal((await observerExit)[0], 0, 'the retained identity-checked backend handle must become signaled');
      const restarted = await launch(data);
      launched.push(restarted);
      await normalStop(restarted.owner, `restart_after_${kind}`);
      parentFacts.push({ kind, node: identity.node, uv: identity.uv, electron: identity.electron });
    }
    console.log(JSON.stringify({ verified: ['installed_v2_owned_launch', 'owner_eof', 'owner_payload',
      'durable_local_shutdown_attempt', 'same_data_restart', 'node_parent_crash', 'electron_parent_crash', 'identity_checked_backend_exit'],
      parentFacts, build: JSON.parse(await readFile(path.join(runtime, 'build.json'), 'utf8')) }));
  } finally {
    if (parent && parent.exitCode === null && parent.signalCode === null) { parent.kill(); await parentExit; }
    if (observer && observer.exitCode === null && observer.signalCode === null) { observer.kill(); await observerExit; }
    for (const { owner, child } of launched) {
      if (owner.state.rootExit) continue;
      child.stdio[3].destroy();
      if (!await owner.waitForExit(10_000)) { child.kill(); assert.ok(await owner.waitForExit(5_000)); }
    }
    assert.equal(path.dirname(directory), path.resolve(tmpdir()));
    assert.ok(path.basename(directory).startsWith('devflow-owned-owner-'));
    await rm(directory, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
    childProcess.spawn = originalSpawn;
    syncBuiltinESMExports();
  }
}
