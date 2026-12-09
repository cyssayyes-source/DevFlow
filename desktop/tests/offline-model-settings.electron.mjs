import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { spawn, spawnSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const filename = fileURLToPath(import.meta.url), desktop = path.dirname(path.dirname(filename));
const require = createRequire(import.meta.url);
if (!process.versions.electron) {
  const selected = process.argv[2];
  if (!selected || !path.isAbsolute(selected)) throw new Error('Explicit existing pinned model directory required; no download');
  const root = await mkdtemp(path.join(tmpdir(), 'devflow-offline-model-electron-'));
  const env = { ...process.env }; delete env.ELECTRON_RUN_AS_NODE; delete env.DEVFLOW_RENDERER_URL;
  try {
    for (const phase of ['write', 'read']) {
      const result = spawnSync(require('electron'), [filename, phase, root, selected], { cwd: desktop, env,
        windowsHide: true, encoding: 'utf8', timeout: 35_000 });
      process.stdout.write(result.stdout ?? ''); process.stderr.write(result.stderr ?? '');
      assert.equal(result.error, undefined); assert.equal(result.status, 0);
    }
  } finally {
    assert.equal(path.dirname(root), path.resolve(tmpdir()));
    assert.ok(path.basename(root).startsWith('devflow-offline-model-electron-'));
    await rm(root, { recursive: true, force: true });
  }
} else {
  const { app, BrowserWindow, dialog } = await import('electron');
  const [phase, root, selected] = process.argv.slice(2);
  assert.ok(['write', 'read'].includes(phase)); assert.ok(path.isAbsolute(root)); assert.ok(path.isAbsolute(selected));
  app.setPath('userData', path.join(root, 'profile'));
  const watchdog = setTimeout(() => { console.error('Electron offline model test deadline'); app.exit(1); }, 30_000);
  const realDialog = dialog.showOpenDialog;
  const calls = [];
  dialog.showOpenDialog = async (_owner, options) => { calls.push(options); return { canceled: false, filePaths: [selected] }; };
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
    const initial = await invoke('window.devflowDesktop.getOfflineModelState()');
    if (phase === 'write') {
      assert.equal(initial.state.selection, null);
      const result = await invoke('window.devflowDesktop.selectOfflineModel("directory")');
      assert.equal(result.ok, true); assert.equal(result.state.selection.verification, 'verified');
      assert.equal(result.state.runtimeAvailable, false);
      assert.deepEqual(calls, [{ properties: ['openDirectory'] }]);
      const encrypted = await readFile(path.join(root, 'profile/offline-model/offline-model.bin'));
      assert.equal(encrypted.includes(Buffer.from(result.state.selection.directory)), false);
      const other = new BrowserWindow({ show: false, webPreferences: {
        preload: path.join(desktop, 'dist/electron/preload/index.cjs'), sandbox: true, contextIsolation: true, nodeIntegration: false } });
      await other.loadURL('devflow://app/');
      assert.equal((await other.webContents.executeJavaScript('window.devflowDesktop.getOfflineModelState()')).code, 'OFFLINE_MODEL_UNAVAILABLE');
      other.destroy();
      dialog.showOpenDialog = realDialog;
      const { NativeOfflineModelPicker } = await import('../dist/electron/main/offlineModelPicker.js');
      const picker = new NativeOfflineModelPicker(() => window), before = BrowserWindow.getAllWindows().length;
      const pending = picker.open('directory');
      let settled = false; void pending.then(() => { settled = true; });
      await new Promise((resolve) => setTimeout(resolve, 300));
      picker.dismiss();
      await new Promise((resolve) => setTimeout(resolve, 100));
      assert.equal(settled, false); assert.equal(window.isDestroyed(), false);
      const hwnd = window.getNativeWindowHandle().readBigUInt64LE().toString();
      const child = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-File', path.join(desktop, 'tests/offline-model-picker-cancel.ps1'),
        '-TargetProcessId', String(process.pid), '-OwnerHandle', hwnd], { windowsHide: true, stdio: 'pipe' });
      const closed = new Promise((resolve, reject) => { child.once('error', reject); child.once('exit', (code) => code === 0 ? resolve() : reject(new Error(`Native cancel helper: ${code}`))); });
      assert.equal((await pending).canceled, true); await closed;
      assert.equal(window.isDestroyed(), false); assert.equal(BrowserWindow.getAllWindows().length, before);
      console.log('Write: actual preload/IPC, real pinned model, safeStorage, foreign sender and retained native picker until OS Cancel passed.');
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
      assert.equal(calls.length, 0);
      console.log('Read: restart, explicit original-path verification and backend-confirmed forget/refusal passed; no network/inference.');
    }
  }
  verify().then(() => { clearTimeout(watchdog); app.exit(0); }, (error) => {
    clearTimeout(watchdog); console.error(error); app.exit(1);
  });
}
