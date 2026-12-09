import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { mkdtemp, readdir, rm } from 'node:fs/promises';
import { createReadStream } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { offlineModelManifest, offlineModelBytes, offlineModelSource } from '../dist/electron/main/offlineModel.generated.js';
const filename = fileURLToPath(import.meta.url), desktop = path.dirname(path.dirname(filename));
const require = createRequire(import.meta.url);
if (!process.versions.electron) {
  const live = process.argv[2] === '--live';
  const probe = process.argv[2] === '--probe';
  const source = live || probe ? '-' : process.argv[2];
  if (!live && !probe && (!source || !path.isAbsolute(source))) throw new Error('Explicit local model, --probe or --live download required');
  const root = await mkdtemp(path.join(tmpdir(), 'devflow-electron-model-download-'));
  const env = { ...process.env }; delete env.ELECTRON_RUN_AS_NODE; delete env.DEVFLOW_RENDERER_URL;
  const started = performance.now();
  try {
    const child = spawn(require('electron'), [filename, live ? 'live' : probe ? 'probe' : 'fixture', root, source],
      { cwd: desktop, env, windowsHide: true, stdio: 'inherit' });
    const code = await new Promise((resolve, reject) => { child.once('error', reject); child.once('exit', resolve); });
    assert.equal(code, 0);
    console.log(JSON.stringify({ live, probe, bytes: probe ? 673 : offlineModelBytes, durationMs: Math.round(performance.now() - started) }));
  } finally {
    assert.equal(path.dirname(root), path.resolve(tmpdir()));
    assert.ok(path.basename(root).startsWith('devflow-electron-model-download-'));
    await rm(root, { recursive: true, force: true });
  }
} else {
  const { app, BrowserWindow, dialog, net, session } = await import('electron');
  const [mode, root, source] = process.argv.slice(2);
  assert.ok(['live', 'fixture', 'probe'].includes(mode)); assert.ok(path.isAbsolute(root));
  app.setPath('userData', path.join(root, 'profile'));
  dialog.showErrorBox = (_title, content) => { console.error(content); app.exit(1); };
  if (mode === 'fixture') dialog.showMessageBox = async (_owner, options) => {
    assert.deepEqual(options.buttons, ['取消', '下载']);
    assert.match(options.detail, /252 MB/);
    return { response: 1, checkboxChecked: false };
  };
  const realFetch = net.fetch.bind(net), sockets = new Set();
  const calls = []; let pendingResponse, window, server, progressTimer, holding = mode === 'fixture';
  const watchdog = setTimeout(() => { console.error('Model download test deadline'); app.exit(1); }, mode === 'live' ? 21 * 60_000 : 60_000);
  async function verify() {
    if (mode === 'fixture') {
      server = createServer((request, response) => {
        const name = new URL(request.url, 'http://localhost').pathname.slice(1);
        assert.ok(Object.hasOwn(offlineModelManifest.files, name));
        response.writeHead(200, { 'Content-Type': 'application/octet-stream', 'Content-Length': offlineModelManifest.files[name][0] });
        response.flushHeaders();
        if (holding) { pendingResponse = response; return; }
        const stream = createReadStream(path.join(source, name));
        response.on('close', () => stream.destroy()); stream.pipe(response);
      });
      server.on('connection', (socket) => { sockets.add(socket); socket.on('close', () => sockets.delete(socket)); });
      await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
      app.once('ready', () => {
        session.fromPartition('offline-model-download', { cache: false }).fetch = async (url, init) => {
        const target = new URL(url), name = path.basename(target.pathname);
        assert.equal(target.pathname, `/${offlineModelManifest.repository}/resolve/${offlineModelManifest.revision}/${name}`);
        assert.equal(init.credentials, 'omit'); assert.equal(init.bypassCustomProtocolHandlers, true); calls.push(name);
        return realFetch(`http://127.0.0.1:${server.address().port}/${name}`, { signal: init.signal, credentials: 'omit' });
        };
      });
    }
    await import('../dist/electron/main/index.js'); await app.whenReady();
    for (let count = 0; count < 200; count++) {
      window = BrowserWindow.getAllWindows().find((item) => item.webContents.getURL().startsWith('devflow://app/'));
      if (window && !window.webContents.isLoading()) break;
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    assert.ok(window);
    if (mode === 'probe') {
      const { fetchOfflineModel } = await import('../dist/electron/main/offlineModelHttp.js');
      const response = await fetchOfflineModel(`https://huggingface.co/${offlineModelManifest.repository}/resolve/${offlineModelManifest.revision}/config.json?download=true`, {});
      assert.equal(response.status, 200);
      const bytes = new Uint8Array(await response.arrayBuffer());
      assert.equal(bytes.length, 673); assert.equal(createHash('sha256').update(bytes).digest('hex'), offlineModelManifest.files['config.json'][1]);
      console.log('Final Electron HTTP configuration: official redirect and exact pinned config bytes passed.'); return;
    }
    if (mode === 'fixture') {
      const { createOfflineModelFetch } = await import('../dist/electron/main/offlineModelHttp.js');
      const isolated = session.fromPartition('offline-model-http-guard-test', { cache: false });
      const requests = [];
      const guardServer = createServer((request, response) => {
        requests.push(request.url);
        assert.equal(request.headers.cookie, undefined); assert.equal(request.headers.authorization, undefined);
        const destination = request.url === '/loop' ? '/loop' : request.url === '/blocked' ? '/blocked-target'
          : request.url === '/redirect' ? '/file' : null;
        if (destination) { response.writeHead(302, { location: destination }); response.end(); }
        else response.end('verified transport');
      });
      await new Promise((resolve) => guardServer.listen(0, '127.0.0.1', resolve));
      const origin = `http://127.0.0.1:${guardServer.address().port}`;
      const guardedFetch = createOfflineModelFetch(isolated, (url) => url.origin === origin && url.pathname !== '/blocked-target');
      await isolated.cookies.set({ url: origin, name: 'test_session', value: 'must_not_send' });
      try {
        const response = await guardedFetch(`${origin}/redirect`, { headers: { Authorization: 'fake-test-only', Cookie: 'fake' } });
        assert.equal(await response.text(), 'verified transport');
        await assert.rejects(guardedFetch(`${origin}/blocked`, {}));
        assert.equal(requests.includes('/blocked-target'), false);
        const beforeLoop = requests.length;
        await assert.rejects(guardedFetch(`${origin}/loop`, {}));
        assert.ok(requests.length - beforeLoop <= 6);
      } finally { guardServer.closeAllConnections(); await new Promise((resolve) => guardServer.close(resolve)); }
      console.log('Actual Chromium session: allowed redirect, forbidden target before request, bounded redirect loop and cookie/authorization omission passed.');
    }
    for (let count = 0; count < 200; count++) {
      window = BrowserWindow.getAllWindows().find((item) => item.webContents.getURL().startsWith('devflow://app/'));
      if (window && !window.webContents.isLoading()) break;
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    assert.ok(window);
    const invoke = (expression) => window.webContents.executeJavaScript(expression);
    const state = await invoke('window.devflowDesktop.getOfflineModelState()');
    assert.equal(state.state.model.manifestSha256, offlineModelSource.sha256);
    assert.equal(state.state.runtimeAvailable, false); assert.equal(calls.length, 0);
    const send = () => invoke(`window.devflowDesktop.downloadOfflineModel(${JSON.stringify(offlineModelSource.sha256)})`);
    if (mode === 'fixture') {
      const pending = send();
      while (!pendingResponse) await new Promise((resolve) => setTimeout(resolve, 10));
      const close = new Promise((resolve) => pendingResponse.once('close', resolve));
      const current = await invoke('window.devflowDesktop.getOfflineModelState()');
      await invoke(`window.devflowDesktop.cancelOfflineModelOperation(${JSON.stringify(current.state.operationId)})`);
      assert.equal((await pending).state.errorCode, 'OFFLINE_MODEL_CANCELLED'); await close;
      assert.deepEqual(await readdir(path.join(root, 'profile/offline-model-files')), []);
      holding = false;
    }
    let polling = false;
    progressTimer = setInterval(async () => {
      if (polling) return; polling = true;
      try {
        const result = await invoke('window.devflowDesktop.getOfflineModelState()');
        console.log(JSON.stringify({ phase: result.state.phase, bytes: result.state.progress?.checkedBytes ?? 0 }));
      } catch {} finally { polling = false; }
    }, 5000);
    const result = await send(); clearInterval(progressTimer);
    assert.equal(result.ok, true); assert.equal(result.state.errorCode, null);
    assert.equal(result.state.selection.verification, 'verified'); assert.equal(result.state.runtimeAvailable, false);
    assert.equal(path.dirname(result.state.selection.directory), path.join(root, 'profile/offline-model-files'));
    assert.deepEqual(await readdir(result.state.selection.directory), Object.keys(offlineModelManifest.files).sort());
    if (mode === 'fixture') assert.equal(calls.length, 7);
    console.log(`Electron ${mode}: production main/preload, original HTTP, verified installed model and metadata passed.`);
    if (server) {
      for (const socket of sockets) socket.destroy();
      await new Promise((resolve) => server.close(resolve));
    }
  }
  verify().then(() => { clearInterval(progressTimer); clearTimeout(watchdog); app.exit(0); }, (error) => {
    clearInterval(progressTimer); clearTimeout(watchdog); console.error(error); app.exit(1);
  });
}
