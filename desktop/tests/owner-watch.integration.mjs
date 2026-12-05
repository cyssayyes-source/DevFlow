import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const filename = fileURLToPath(import.meta.url);
const root = path.resolve(fileURLToPath(new URL('../../', import.meta.url)));
const require = createRequire(import.meta.url);
const python = execFileSync(path.join(root, '.venv/Scripts/python.exe'),
  ['-I', '-c', 'import sys; print(sys._base_executable)'], { encoding: 'utf8', windowsHide: true }).trim();
const childProgram = String.raw`
import ctypes,json,msvcrt,os,pathlib,sys,threading
from ctypes import wintypes as w
k=ctypes.WinDLL('kernel32',use_last_error=True)
k.GetFileType.argtypes=[w.HANDLE];k.GetFileType.restype=w.DWORD
k.GetCurrentProcess.restype=w.HANDLE
k.GetProcessTimes.argtypes=[w.HANDLE,*([ctypes.POINTER(w.FILETIME)]*4)];k.GetProcessTimes.restype=w.BOOL
times=[w.FILETIME() for _ in range(4)]
assert k.GetProcessTimes(k.GetCurrentProcess(),*(ctypes.byref(t) for t in times))
created=(times[0].dwHighDateTime<<32)|times[0].dwLowDateTime
handle=msvcrt.get_osfhandle(3)
kind=k.GetFileType(handle)
assert kind==3,kind
finished=threading.Event()
evidence=pathlib.Path(sys.argv[1])
def watchdog():
 if not finished.wait(10):
  evidence.write_text(json.dumps({'result':'timeout'}));os._exit(70)
threading.Thread(target=watchdog,daemon=True).start()
print(json.dumps({'pid':os.getpid(),'creation_time':str(created),'file_type':kind,'fd':3}),flush=True)
try:
 value=os.read(3,1)
 result={'result':'eof' if value==b'' else 'unexpected_data','bytes':len(value)}
except OSError as error:
 result={'result':'error','errno':error.errno,'winerror':getattr(error,'winerror',None)}
evidence.write_text(json.dumps(result))
finished.set()
os._exit(0 if result['result']=='eof' else 1)
`;
const observerProgram = String.raw`
import ctypes,json,pathlib,sys
from ctypes import wintypes as w
k=ctypes.WinDLL('kernel32',use_last_error=True)
k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
k.GetProcessTimes.argtypes=[w.HANDLE,*([ctypes.POINTER(w.FILETIME)]*4)];k.GetProcessTimes.restype=w.BOOL
k.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD];k.WaitForSingleObject.restype=w.DWORD
k.GetExitCodeProcess.argtypes=[w.HANDLE,ctypes.POINTER(w.DWORD)];k.GetExitCodeProcess.restype=w.BOOL
k.CloseHandle.argtypes=[w.HANDLE]
h=k.OpenProcess(0x100000|0x1000,False,int(sys.argv[1]));assert h
try:
 times=[w.FILETIME() for _ in range(4)]
 assert k.GetProcessTimes(h,*(ctypes.byref(t) for t in times))
 assert (times[0].dwHighDateTime<<32)|times[0].dwLowDateTime==int(sys.argv[2])
 print('watching',flush=True)
 assert k.WaitForSingleObject(h,8000)==0
 code=w.DWORD();assert k.GetExitCodeProcess(h,ctypes.byref(code))
 pathlib.Path(sys.argv[3]).write_text(json.dumps({'exit_code':code.value}))
finally:k.CloseHandle(h)
`;

function line(stream, processExit) {
  return new Promise((resolve, reject) => {
    let buffer = '';
    const cleanup = () => { clearTimeout(timer); stream.off('data', data); stream.off('error', fail); };
    const fail = (error) => { cleanup(); reject(error); };
    const timer = setTimeout(() => fail(new Error('Owned fixture output deadline')), 5000);
    const data = (chunk) => {
      buffer += chunk.toString('utf8');
      if (buffer.length > 4096) { fail(new Error('Fixture output exceeded bound')); return; }
      let end;
      while ((end = buffer.indexOf('\n')) >= 0) {
        const value = buffer.slice(0, end).trim();
        buffer = buffer.slice(end + 1);
        if (value) { cleanup(); resolve(value); return; }
      }
    };
    stream.on('data', data);
    stream.on('error', fail);
    void processExit.then(() => fail(new Error('Fixture exited before observation')));
  });
}

function child(evidence) {
  const process = spawn(python, ['-I', '-c', childProgram, evidence], { windowsHide: true,
    stdio: ['pipe', 'pipe', 'pipe', 'pipe'] });
  const exit = once(process, 'exit');
  process.stderr.resume();
  process.stdin.end();
  return { process, exit };
}

if (process.argv[2] === '--fixture-parent') {
  const owned = child(process.argv[3]);
  const metadata = JSON.parse(await line(owned.process.stdout, owned.exit));
  console.log(JSON.stringify({ ...metadata, parent_node: process.version, parent_uv: process.versions.uv,
    parent_electron: process.versions.electron ?? null }));
  await owned.exit;
} else {
  assert.equal(process.platform, 'win32');
  const directory = await mkdtemp(path.join(tmpdir(), 'devflow-owner-watch-'));
  let parent;
  let parentExit;
  let direct;
  let watcher;
  let watcherExit;
  try {
    const cleanEvidence = path.join(directory, 'clean.json');
    direct = child(cleanEvidence);
    const metadata = JSON.parse(await line(direct.process.stdout, direct.exit));
    assert.equal(metadata.file_type, 3);
    assert.equal(metadata.fd, 3);
    direct.process.stdio[3].destroy();
    assert.equal((await direct.exit)[0], 0);
    assert.deepEqual(JSON.parse(await readFile(cleanEvidence, 'utf8')), { result: 'eof', bytes: 0 });

    const crashes = [];
    for (const [name, executable] of [['node', process.execPath], ['electron', require('electron')]]) {
      const crashEvidence = path.join(directory, `${name}-crash.json`);
      const environment = { ...process.env };
      delete environment.ELECTRON_RUN_AS_NODE;
      parent = spawn(executable, [filename, '--fixture-parent', crashEvidence], {
        windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'], env: environment });
      parentExit = once(parent, 'exit');
      parent.stderr.resume();
      const nested = JSON.parse(await line(parent.stdout, parentExit));
      const exitEvidence = path.join(directory, `${name}-exit.json`);
      watcher = spawn(python, ['-I', '-c', observerProgram, String(nested.pid), nested.creation_time, exitEvidence], {
        windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
      watcherExit = once(watcher, 'exit');
      watcher.stderr.resume();
      assert.equal(await line(watcher.stdout, watcherExit), 'watching');
      assert.equal(parent.kill(), true);
      await parentExit;
      assert.equal((await watcherExit)[0], 0, 'retained identity-checked process handle must become signaled');
      const exitResult = JSON.parse(await readFile(exitEvidence, 'utf8'));
      const crashResult = await readFile(crashEvidence, 'utf8').then(JSON.parse).catch((error) => {
        if (error.code === 'ENOENT') return null;
        throw error;
      });
      assert.notEqual(exitResult.exit_code, 70, 'watchdog expiry is not owner-loss proof');
      crashes.push({ name, exitResult, crashResult, parent_node: nested.parent_node,
        parent_uv: nested.parent_uv, parent_electron: nested.parent_electron });
    }
    console.log(JSON.stringify({ verified: ['node_stdio3_to_crt_fd3', 'real_pipe_handle', 'clean_close_eof',
      'identity_checked_child_exit_after_parent_kill'], parent_crash: crashes,
      node: process.version, uv: process.versions.uv, python }));
  } finally {
    if (direct && direct.process.exitCode === null && direct.process.signalCode === null) {
      direct.process.stdio[3].destroy();
      await direct.exit;
    }
    if (parent && parent.exitCode === null && parent.signalCode === null) { parent.kill(); await parentExit; }
    if (watcher && watcher.exitCode === null && watcher.signalCode === null) {
      watcher.kill();
      await watcherExit;
    }
    assert.equal(path.dirname(directory), path.resolve(tmpdir()));
    assert.ok(path.basename(directory).startsWith('devflow-owner-watch-'));
    await rm(directory, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
}
