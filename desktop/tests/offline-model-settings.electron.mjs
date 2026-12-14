import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { spawnSync } from 'node:child_process';
import { mkdtemp, readFile, realpath, rm } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const filename = fileURLToPath(import.meta.url), desktop = path.dirname(path.dirname(filename));
const require = createRequire(import.meta.url);
if (!process.versions.electron) {
  const selected = process.argv[2];
  if (!selected || !path.isAbsolute(selected)) throw new Error('Explicit existing pinned model directory required; no download');
  const root = await mkdtemp(path.join(desktop, '.test-offline-model-electron-'));
  const env = { ...process.env }; delete env.ELECTRON_RUN_AS_NODE; delete env.DEVFLOW_RENDERER_URL;
  try {
    for (const phase of ['write', 'read']) {
      const result = spawnSync(require('electron'), [filename, phase, root, selected], { cwd: desktop, env,
        windowsHide: true, encoding: 'utf8', timeout: 35_000 });
      process.stdout.write(result.stdout ?? ''); process.stderr.write(result.stderr ?? '');
      assert.equal(result.error, undefined); assert.equal(result.status, 0);
    }
  } finally {
    assert.equal(path.dirname(root), desktop);
    assert.ok(path.basename(root).startsWith('.test-offline-model-electron-'));
    await rm(root, { recursive: true, force: true });
  }
} else {
  const { app, BrowserWindow } = await import('electron');
  const [phase, root, selected] = process.argv.slice(2);
  assert.ok(['write', 'read'].includes(phase)); assert.ok(path.isAbsolute(root)); assert.ok(path.isAbsolute(selected));
  app.setPath('userData', path.join(root, 'profile'));
  const watchdog = setTimeout(() => { console.error('Electron offline model test deadline'); app.exit(1); }, 30_000);
  async function verify() {
    await import('../dist/electron/main/index.js');
    await app.whenReady();
    let window;
    for (let attempt = 0; attempt < 200; attempt++) {
      window = BrowserWindow.getAllWindows().find((item) => item.webContents.getURL().startsWith('devflow://app/'));
      if (window && !window.webContents.isLoading()) break;
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    assert.ok(window);
    const invoke = (expression) => window.webContents.executeJavaScript(expression);
    assert.equal(await invoke('typeof window.devflowDesktop.getOfflineModelState'), 'function');
    assert.equal(await invoke('typeof window.require'), 'undefined');
    await invoke('(window.__appDialogRequests = [], window.devflowDesktop.onAppDialog((request) => window.__appDialogRequests.push(request)), true)');
    const initial = await invoke('window.devflowDesktop.getOfflineModelState()');
    if (phase === 'write') {
      assert.equal(initial.state.selection, null);
      const canonicalSelected = await realpath(selected);
      const selectionPromise = invoke('window.devflowDesktop.selectOfflineModel("directory")');
      for (let attempt = 0; attempt < 200 && !(await invoke('Boolean(document.querySelector(".app-native-dialog[open]"))')); attempt++)
        await new Promise((resolve) => setTimeout(resolve, 25));
      assert.equal(await invoke('Boolean(document.querySelector(".app-native-dialog[open]"))'), true);
      const escapedPath = JSON.stringify(canonicalSelected);
      await invoke(`(() => { const input = document.querySelector('.app-picker-path'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(input, ${escapedPath}); input.dispatchEvent(new Event('input', { bubbles: true })); document.querySelector('.app-picker-go').click(); })()`);
      for (let attempt = 0; attempt < 200 && (await invoke('document.querySelector(".app-picker-path")?.value')) !== canonicalSelected; attempt++)
        await new Promise((resolve) => setTimeout(resolve, 25));
      assert.equal(await invoke('document.querySelector(".app-picker-path")?.value'), canonicalSelected);
      await invoke('document.querySelector(".app-picker-choose").click()');
      const result = await selectionPromise;
      assert.equal(result.ok, true); assert.equal(result.state.selection.verification, 'verified');
      assert.equal(result.state.runtimeAvailable, false);
      const dialogRequests = await invoke('window.__appDialogRequests');
      assert.equal(dialogRequests.length, 1); assert.equal(dialogRequests[0].kind, 'picker');
      assert.equal(dialogRequests[0].pickerKind, 'directory');
      const encrypted = await readFile(path.join(root, 'profile/offline-model/offline-model.bin'));
      assert.equal(encrypted.includes(Buffer.from(result.state.selection.directory)), false);
      const other = new BrowserWindow({ show: false, webPreferences: {
        preload: path.join(desktop, 'dist/electron/preload/index.cjs'), sandbox: true, contextIsolation: true, nodeIntegration: false } });
      await other.loadURL('devflow://app/');
      assert.equal((await other.webContents.executeJavaScript('window.devflowDesktop.getOfflineModelState()')).code, 'OFFLINE_MODEL_UNAVAILABLE');
      other.destroy();
      assert.equal(window.isDestroyed(), false);
      console.log('Write: actual preload/IPC, in-app model folder picker, safeStorage and foreign sender passed without an OS dialog.');
    } else {
      assert.equal(initial.state.selection.verification, 'unverified'); assert.equal(initial.state.progress, null);
      const id = initial.state.selection.id;
      const result = await invoke('window.devflowDesktop.verifyOfflineModelSelection()');
      assert.equal(result.state.selection.id, id); assert.equal(result.state.selection.verification, 'verified');
      const forgotten = (await invoke('window.devflowDesktop.forgetOfflineModelSelection()')).state;
      if (forgotten.backend.connected) assert.equal(forgotten.selection, null);
      else {
        assert.equal(forgotten.selection.id, id);
        assert.equal(forgotten.backend.errorCode, 'INDEX_BACKEND_UNAVAILABLE');
      }
      console.log('Read: restart, explicit original-path verification and backend-confirmed forget/refusal passed; no network/inference.');
    }
  }
  verify().then(() => { clearTimeout(watchdog); app.exit(0); }, (error) => {
    clearTimeout(watchdog); console.error(error); app.exit(1);
  });
}
