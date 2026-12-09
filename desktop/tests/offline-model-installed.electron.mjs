import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { lstat, mkdir, mkdtemp, readFile, readdir, realpath, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { offlineModelManifest, offlineModelBytes, offlineModelSource } from '../dist/electron/main/offlineModel.generated.js';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const { extractFile } = require('@electron/asar');
const desktop = fileURLToPath(new URL('../', import.meta.url));
assert.equal(process.platform, 'win32');
assert.equal(process.argv.length, 4, 'Pass the actual package and existing pinned model directories');
const installed = await realpath(process.argv[2]), model = await realpath(process.argv[3]);
const manifest = JSON.parse(await readFile(path.join(installed, 'package-manifest.json'), 'utf8'));
assert.equal(manifest.owner, 'devflow-windows-package');
assert.equal(manifest.payload_sha256, createHash('sha256').update(JSON.stringify(manifest.files)).digest('hex'));
assert.deepEqual(extractFile(path.join(installed, 'resources/app.asar'), path.join('dist', 'electron', 'main', 'offlineModel.generated.js')),
  await readFile(path.join(desktop, 'dist/electron/main/offlineModel.generated.js')));
const root = await mkdtemp(path.join(tmpdir(), 'devflow-model-installed-'));
const profile = path.join(root, 'profile with spaces \u6d4b\u8bd5');
const output = path.resolve(desktop, '../output/playwright');
const modelRoot = path.join(profile, 'offline-model-files');
const journalPath = path.join(profile, 'offline-model/offline-model.bin');
const evidencePath = path.join(profile, 'exit-evidence.json');
const env = { ...process.env }; delete env.ELECTRON_RUN_AS_NODE; delete env.DEVFLOW_RENDERER_URL;
const requests = [], sockets = new Set(), errors = [];
let hold = false, heldResponse, application, page;
const server = createServer((request, response) => {
  const name = new URL(request.url, 'http://localhost').pathname.slice(1);
  if (!Object.hasOwn(offlineModelManifest.files, name)) { response.writeHead(404); response.end(); return; }
  requests.push(name);
  response.writeHead(200, { 'content-type': 'application/octet-stream', 'content-length': offlineModelManifest.files[name][0] });
  if (hold) {
    heldResponse = response;
    const stream = createReadStream(path.join(model, name), { start: 0, end: 31 });
    response.on('close', () => stream.destroy());
    stream.pipe(response, { end: false });
  } else {
    const stream = createReadStream(path.join(model, name));
    response.on('close', () => stream.destroy()); stream.pipe(response);
  }
});
server.on('connection', (socket) => { sockets.add(socket); socket.on('close', () => sockets.delete(socket)); });
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const origin = `http://127.0.0.1:${server.address().port}`;
const urls = Object.keys(offlineModelManifest.files).map((name) =>
  `https://huggingface.co/${offlineModelManifest.repository}/resolve/${offlineModelManifest.revision}/${name}?download=true`);
const started = performance.now();
async function waitValue(read, accepts, timeoutMs = 30_000) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const value = await read();
    if (accepts(value)) return value;
    assert.ok(Date.now() < deadline, `Timed out waiting for actual state: ${JSON.stringify(value)}`);
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}
async function launch() {
  application = await electron.launch({ executablePath: path.join(installed, 'DevFlow.exe'),
    args: [`--user-data-dir=${profile}`], cwd: installed, env, timeout: 30_000 });
  page = await application.firstWindow(); page.on('pageerror', (error) => errors.push(error.message));
  await waitValue(() => page.evaluate(() => window.devflowDesktop?.getBackendStatus()), (status) => status?.phase === 'ready');
  await page.getByTestId('persistent-workbench').waitFor();
  const facts = await application.evaluate(({ app, session, dialog }, { origin, urls, evidencePath }) => {
    const child = process._getActiveHandles().find((item) => item.constructor.name === 'ChildProcess' && item.spawnargs?.includes('--owner-fd'));
    if (!child || child.exitCode !== null) throw new Error('Original live backend missing');
    const trace = { backendPid: child.pid, backendExit: null, dialogs: 0, downloadDialogs: 0, downloadResponse: 1, requests: [] };
    globalThis.__modelInstalledTrace = trace;
    child.once('exit', (code, signal) => { trace.backendExit = { code, signal }; });
    dialog.showMessageBox = async (_owner, options) => {
      if (options.buttons?.join(',') === '取消,下载') {
        if (!options.detail.includes('252 MB')) throw new Error('Missing pinned native download confirmation');
        trace.downloadDialogs += 1; return { response: trace.downloadResponse, checkboxChecked: false };
      }
      trace.dialogs += 1; return { response: 1, checkboxChecked: false };
    };
    app.once('will-quit', () => process.getBuiltinModule('fs').writeFileSync(evidencePath, JSON.stringify(trace)));
    // Only the test-owned transport changes. The packaged downloader, IPC, verifier and exit owners remain original.
    const fixture = session.fromPartition('offline-model-installed-http-fixture', { cache: false });
    session.fromPartition('offline-model-download', { cache: false }).fetch = async (url, options) => {
      if (!urls.includes(url) || options.credentials !== 'omit' || options.bypassCustomProtocolHandlers !== true) {
        throw new Error('Unexpected model request');
      }
      trace.requests.push(url);
      return fixture.fetch(`${origin}/${new URL(url).pathname.split('/').at(-1)}`,
        { signal: options.signal, credentials: 'omit', cache: 'no-store', bypassCustomProtocolHandlers: true });
    };
    return { packaged: app.isPackaged, appPath: app.getAppPath(), userData: app.getPath('userData'),
      backend: child.spawnfile, backendPid: child.pid };
  }, { origin, urls, evidencePath });
  assert.equal(facts.packaged, true);
  assert.equal(facts.appPath, path.join(installed, 'resources/app.asar'));
  assert.equal(path.resolve(facts.userData), profile);
  assert.equal(facts.backend, path.join(installed, 'resources/backend-runtime/python/python.exe'));
  const status = await page.evaluate(() => window.devflowDesktop.getBackendStatus());
  assert.equal(status.health, 'healthy');
  assert.equal(status.capabilities.includes('desktop-generation.v1'), false);
  assert.equal(await page.evaluate(() => typeof window.require), 'undefined');
  await page.getByRole('button', { name: '\u8bbe\u7f6e', exact: true }).click();
  await page.getByRole('navigation', { name: '\u8bbe\u7f6e\u5206\u7c7b' }).getByRole('button', { name: '\u5de5\u5177', exact: true }).click();
  await page.getByRole('region', { name: '\u672c\u5730\u8bed\u4e49\u6a21\u578b' }).waitFor();
  return facts;
}
const state = () => page.evaluate(() => window.devflowDesktop.getOfflineModelState());
const region = () => page.getByRole('region', { name: '\u672c\u5730\u8bed\u4e49\u6a21\u578b' });
async function beginDownload() {
  await region().getByRole('button', { name: '\u4e0b\u8f7d\u6a21\u578b', exact: true }).click();
}
async function close() {
  if (!application) return;
  const process = application.process();
  await application.close(); application = undefined;
  assert.equal(process.exitCode, 0);
  const trace = JSON.parse(await readFile(evidencePath, 'utf8'));
  assert.deepEqual(trace.backendExit, { code: 0, signal: null });
  assert.equal(trace.dialogs, 1);
  return trace;
}
try {
  await mkdir(output, { recursive: true });
  const first = await launch();
  const initial = await state();
  assert.equal(initial.ok, true); assert.equal(initial.state.selection, null);
  assert.equal(initial.state.model.manifestSha256, offlineModelSource.sha256);
  assert.equal(initial.state.runtimeAvailable, false);
  await application.evaluate(() => { globalThis.__modelInstalledTrace.downloadResponse = 0; });
  await region().getByRole('button', { name: '\u4e0b\u8f7d\u6a21\u578b', exact: true }).click();
  await waitValue(state, (result) => result.ok && result.state.errorCode === 'OFFLINE_MODEL_CANCELLED');
  assert.equal(await application.evaluate(() => globalThis.__modelInstalledTrace.downloadDialogs), 1);
  assert.equal(requests.length, 0);
  await application.evaluate(() => { globalThis.__modelInstalledTrace.downloadResponse = 1; });
  await beginDownload();
  const saved = (await waitValue(state, (result) => result.ok && result.state.selection?.verification === 'verified', 60_000)).state;
  assert.equal(saved.errorCode, null); assert.equal(saved.runtimeAvailable, false);
  assert.equal(path.dirname(saved.selection.directory), modelRoot);
  assert.deepEqual(requests, Object.keys(offlineModelManifest.files));
  for (const [name, [size, digest]] of Object.entries(offlineModelManifest.files)) {
    const target = path.join(saved.selection.directory, name);
    assert.equal((await lstat(target)).size, size);
    const hash = createHash('sha256'); for await (const chunk of createReadStream(target)) hash.update(chunk);
    assert.equal(hash.digest('hex'), digest);
  }
  const journal = await readFile(journalPath);
  assert.equal(journal.includes(Buffer.from(saved.selection.directory)), false);
  await region().scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(output, 'offline-model-installed.png') });
  await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setContentSize(640, 720));
  await region().scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(output, 'offline-model-installed-narrow.png') });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);

  hold = true;
  await beginDownload();
  await waitValue(state, (result) => result.ok && result.state.phase === 'downloading' && result.state.progress?.checkedBytes > 0);
  assert.ok(heldResponse);
  const closedResponse = new Promise((resolve) => heldResponse.once('close', resolve));
  const originalStage = (await readdir(modelRoot)).filter((name) => name.startsWith('.download-'));
  assert.equal(originalStage.length, 1);
  const exit = await close();
  await closedResponse;
  assert.equal(exit.backendPid, first.backendPid); assert.equal(exit.requests.length, 7);
  assert.deepEqual(await readdir(modelRoot), [path.basename(saved.selection.directory)]);
  assert.deepEqual(await readFile(journalPath), journal);

  const beforeRestart = requests.length;
  const second = await launch(); assert.notEqual(second.backendPid, first.backendPid);
  const restored = (await state()).state;
  assert.equal(restored.selection.id, saved.selection.id);
  assert.equal(restored.selection.directory, saved.selection.directory);
  assert.equal(restored.selection.verification, 'unverified');
  assert.equal(restored.progress, null); assert.equal(requests.length, beforeRestart);
  await region().getByRole('button', { name: '\u91cd\u65b0\u6821\u9a8c', exact: true }).click();
  await waitValue(state, (result) => result.ok && result.state.selection?.verification === 'verified');
  assert.equal(requests.length, beforeRestart);
  await region().getByRole('button', { name: '\u6e05\u9664\u6a21\u578b\u4f4d\u7f6e', exact: true }).click();
  await waitValue(state, (result) => result.ok && result.state.selection === null);
  assert.equal((await lstat(saved.selection.directory)).isDirectory(), true);
  assert.equal((await close()).requests.length, 0);
  await launch(); assert.equal((await state()).state.selection, null);
  assert.equal(requests.length, beforeRestart); assert.equal((await close()).requests.length, 0);
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({ payload_sha256: manifest.payload_sha256, bytes: offlineModelBytes,
    verified: ['actual_packaged_main_preload_ui', 'confirm_before_request', 'exact_model_install', 'encrypted_metadata',
      'active_download_managed_exit', 'original_backend_exit', 'no_partial_stage', 'previous_model_retained',
      'restart_unverified_without_network', 'explicit_reverify', 'persistent_forget', 'runtime_stays_disabled'],
    durationMs: Math.round(performance.now() - started) }));
} catch (error) {
  console.error(JSON.stringify({ durationMs: Math.round(performance.now() - started), requests: requests.length,
    lastState: application ? await state().catch(() => null) : null }));
  throw error;
} finally {
  if (application) await close();
  for (const socket of sockets) socket.destroy();
  await new Promise((resolve) => server.close(resolve));
  assert.equal(path.dirname(root), path.resolve(tmpdir()));
  assert.ok(path.basename(root).startsWith('devflow-model-installed-'));
  await rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
