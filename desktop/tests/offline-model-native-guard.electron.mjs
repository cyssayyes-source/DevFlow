import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { spawn } from 'node:child_process';
import { mkdtemp, readdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { offlineModelSource } from '../dist/electron/main/offlineModel.generated.js';

const filename = fileURLToPath(import.meta.url), desktop = path.dirname(path.dirname(filename));
const require = createRequire(import.meta.url);
if (!process.versions.electron) {
  const directory = await mkdtemp(path.join(tmpdir(), 'devflow-native-download-guard-'));
  const env = { ...process.env }; delete env.ELECTRON_RUN_AS_NODE; delete env.DEVFLOW_RENDERER_URL;
  try {
    const child = spawn(require('electron'), [filename, directory], { cwd: desktop, env, windowsHide: true, stdio: 'inherit' });
    const result = await new Promise((resolve, reject) => { child.once('error', reject); child.once('exit', resolve); });
    assert.equal(result, 0);
  } finally {
    assert.equal(path.dirname(directory), path.resolve(tmpdir()));
    assert.ok(path.basename(directory).startsWith('devflow-native-download-guard-'));
    await rm(directory, { recursive: true, force: true });
  }
} else {
  const { app, BrowserWindow, dialog, session } = await import('electron');
  const directory = process.argv[2]; assert.ok(path.isAbsolute(directory));
  app.setPath('userData', path.join(directory, 'profile'));
  const watchdog = setTimeout(() => { console.error('Native download guard deadline'); app.exit(1); }, 30_000);
  let calls = 0, fetches = 0, response = 0, release, entered;
  dialog.showMessageBox = async (owner, options) => {
    assert.ok(!owner.isDestroyed()); assert.deepEqual(options.buttons, ['取消', '下载']);
    assert.equal(options.defaultId, 0); assert.equal(options.cancelId, 0); assert.match(options.detail, /252 MB/);
    calls++; entered?.();
    if (response === 'pending') return new Promise((resolve) => { release = () => resolve({ response: 1, checkboxChecked: false }); });
    return { response, checkboxChecked: false };
  };
  dialog.showErrorBox = (_title, content) => { console.error(content); app.exit(1); };
  async function verify() {
    await import('../dist/electron/main/index.js'); await app.whenReady();
    session.fromPartition('offline-model-download', { cache: false }).fetch = async () => { fetches++; throw new Error('No download authorized'); };
    let window;
    for (let attempt = 0; attempt < 200; attempt++) {
      window = BrowserWindow.getAllWindows().find((value) => value.webContents.getURL().startsWith('devflow://app/'));
      if (window && !window.webContents.isLoading()) break;
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    assert.ok(window);
    const invoke = (expression) => window.webContents.executeJavaScript(expression);
    assert.equal(await invoke('typeof window.devflowDesktop.setOfflineModelEnabled'), 'function');
    const invalid = await invoke('window.devflowDesktop.downloadOfflineModel({ confirmed: true, url: "https://example.com" })');
    assert.equal(invalid.code, 'OFFLINE_MODEL_INVALID_REQUEST'); assert.equal(calls, 0);
    const download = () => invoke(`window.devflowDesktop.downloadOfflineModel(${JSON.stringify(offlineModelSource.sha256)})`);
    assert.equal((await download()).state.errorCode, 'OFFLINE_MODEL_CANCELLED');
    assert.equal(calls, 1); assert.equal(fetches, 0);
    const nativeEntered = new Promise((resolve) => { entered = resolve; }); response = 'pending';
    const pending = download(); await nativeEntered;
    const state = await invoke('window.devflowDesktop.getOfflineModelState()');
    assert.equal(state.state.phase, 'selecting'); assert.ok(state.state.operationId);
    let cancelled = false;
    const cancel = invoke(`window.devflowDesktop.cancelOfflineModelOperation(${JSON.stringify(state.state.operationId)})`).then(() => { cancelled = true; });
    await new Promise((resolve) => setTimeout(resolve, 50)); assert.equal(cancelled, false);
    release(); await cancel; assert.equal((await pending).state.errorCode, 'OFFLINE_MODEL_CANCELLED');
    assert.equal(calls, 2); assert.equal(fetches, 0);
    assert.deepEqual(await readdir(path.join(directory, 'profile/offline-model-files')).catch((error) => {
      if (error.code === 'ENOENT') return []; throw error;
    }), []);
    console.log('Production Electron main/preload/IPC: fixed native confirmation, denial before I/O, original modal retention and cancellation passed; zero model requests.');
  }
  verify().then(() => { clearTimeout(watchdog); app.exit(0); }, (error) => { clearTimeout(watchdog); console.error(error); app.exit(1); });
}
