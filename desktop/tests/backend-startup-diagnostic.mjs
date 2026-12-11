import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdtemp, mkdir, readFile, realpath, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { verifyWindowsPackage } from '../scripts/verify-windows-package.mjs';
import { StartupHandshake } from '../dist/electron/main/backend/lifecycleHandshake.js';

assert.equal(process.argv.length, 3, 'Pass one immutable package directory');
const original = await realpath(process.argv[2]);
const { manifest } = await verifyWindowsPackage(original);
const runtime = path.join(original, 'resources/backend-runtime');
const directory = await mkdtemp(path.join(tmpdir(), 'devflow-startup-profile-'));
const data = path.join(directory, 'data');
await mkdir(data);
const allowed = new Set(['systemroot', 'windir', 'comspec', 'temp', 'tmp', 'userprofile', 'localappdata',
  'appdata', 'programdata', 'homedrive', 'homepath', 'path', 'lang', 'lc_all']);
const env = Object.fromEntries(Object.entries(process.env).filter(([name, value]) => allowed.has(name.toLowerCase()) && !value.includes('\0')));
Object.assign(env, { PYTHONNOUSERSITE: '1', PYTHONDONTWRITEBYTECODE: '1' });
const handshake = new StartupHandshake({ api: [2], event: [2], hitl: [1], question: [1], tools: [2], graph: [1] },
  ['desktop.lifecycle', 'projection.read', 'desktop.owner_watch', 'desktop-profiles.v3', 'desktop-generation.v2', 'desktop-generation.v3',
    'logical-observation.v2', 'run.control', 'local-index.v1', 'workspace-validation.v1'], 2);
const started = performance.now();
const child = spawn(path.join(runtime, 'python/python.exe'), ['-I', '-B',
  fileURLToPath(new URL('./fixtures/backend-startup-profile.py', import.meta.url)), path.join(runtime, 'application'), data, directory],
{ cwd: path.join(runtime, 'application'), env, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe', 'pipe'] });
let exit = null, stderrBytes = 0, client, ready = false, safe = false, errorCode = null, listeningMs = null;
const exited = new Promise((resolve) => {
  child.once('exit', (code, signal) => { exit = { code, signal }; resolve(exit); });
  child.once('error', () => { exit = { code: null, signal: null, spawnFailed: true }; resolve(exit); });
});
child.stdin.on('error', () => {}); child.stdout.on('error', () => {}); child.stdio[3].on('error', () => {});
child.stderr.on('data', (chunk) => { stderrBytes += chunk.length; });
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function waitExit(ms) {
  let timer;
  try { return await Promise.race([exited, new Promise((resolve) => { timer = setTimeout(() => resolve(null), ms); })]); }
  finally { clearTimeout(timer); }
}
try {
  client = await handshake.exchange({ input: child.stdin, output: child.stdout,
    verifyChild: () => exit === null && !child.killed }, { handshakeTimeoutMs: Math.max(1, Math.floor(20_000 - (performance.now() - started))) });
  listeningMs = Math.round(performance.now() - started);
  ready = (await client.readiness()).phase === 'ready';
  assert.equal(ready, true);
  let status = await client.requestShutdown('startup_diagnostic_exit');
  for (let count = 0; !status.safe_to_exit && count < 100; count++) { await pause(100); status = await client.shutdownStatus(); }
  safe = status.safe_to_exit;
  assert.equal(safe, true);
  const result = await waitExit(10_000);
  assert.equal(result?.code, 0);
} catch (error) {
  errorCode = typeof error.code === 'string' ? error.code : 'DIAGNOSTIC_FAILED';
  process.exitCode = 1;
} finally {
  client?.close();
  if (!exit) {
    child.stdio[3].destroy();
    await waitExit(100);
    // Only a pre-Listening launch may be terminated by this diagnostic.
    if (!exit && !client) { child.kill(); await waitExit(5_000); }
  }
  assert.ok(exit, 'Original child still owns resources; retain it for inspection');
  await verifyWindowsPackage(original, { expectedPayloadSha256: manifest.payload_sha256 });
  const profile = JSON.parse(await readFile(path.join(directory, 'startup-profile.json'), 'utf8'));
  const frames = new Map(), applicationFrames = new Map();
  for (const sample of profile.samples) {
    const top = sample.stack[0];
    if (top) { const key = `${top.file}:${top.function}`; frames.set(key, (frames.get(key) ?? 0) + 1); }
    const own = sample.stack.find((frame) => frame.file.startsWith('application/devflow/') || frame.file.startsWith('application/contracts/'));
    if (own) { const key = `${own.file}:${own.function}`; applicationFrames.set(key, (applicationFrames.get(key) ?? 0) + 1); }
  }
  const sorted = (counts) => [...counts].sort((left, right) => right[1] - left[1]).slice(0, 20);
  const report = { payloadSha256: manifest.payload_sha256, ready, safe, listeningMs, errorCode, exit,
    stderrBytes, wallMs: profile.wall_ms, cpuMs: profile.cpu_ms, complete: profile.complete,
    samples: profile.samples.length, topFrames: sorted(frames), applicationFrames: sorted(applicationFrames), directory };
  await writeFile(path.join(directory, 'result.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report));
}
