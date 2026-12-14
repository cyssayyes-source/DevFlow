import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { cp, mkdtemp, realpath, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { verifyWindowsPackage } from '../scripts/verify-windows-package.mjs';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const { listPackage } = require('@electron/asar');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
assert.equal(process.argv.length, 3, 'Pass the generated package directory');
const original = await realpath(process.argv[2]);
assert.equal(path.dirname(original), path.join(desktop, 'release'));
const { manifest } = await verifyWindowsPackage(original);
const entries = listPackage(path.join(original, 'resources/app.asar')).map((entry) => entry.replaceAll('\\', '/'));
assert.ok(entries.includes('/dist/electron/main/index.js'));
assert.ok(entries.includes('/dist/electron/preload/index.cjs'));
assert.ok(entries.includes('/dist/index.html'));
for (const prefix of ['/src/', '/tests/', '/scripts/', '/.git/', '/.backend-runtime/']) {
  assert.ok(!entries.some((entry) => entry.startsWith(prefix)), prefix);
}
assert.ok(!entries.some((entry) => /(?:^|\/)(?:APIKEY\.txt|\.env(?:\..*)?)$/i.test(entry)));
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-packaged-'));
const installed = path.join(temporary, 'application with spaces \u6d4b\u8bd5');
const profile = path.join(temporary, 'fresh profile \u6d4b\u8bd5');
let application;
let second;
let page;
const env = { ...process.env, DEVFLOW_RENDERER_URL: 'http://127.0.0.1:9/', PYTHONPATH: 'C:/nonexistent-untrusted', PYTHONHOME: 'C:/nonexistent-untrusted' };
delete env.ELECTRON_RUN_AS_NODE;
async function launch() {
  const instance = await electron.launch({ executablePath: path.join(installed, 'DevFlow.exe'), args: [`--user-data-dir=${profile}`], cwd: temporary, env });
  application = instance;
  page = await instance.firstWindow();
  const startupWaitMs = Number.parseInt(process.env.DEVFLOW_PACKAGED_STARTUP_WAIT_MS ?? '120000', 10);
  assert.ok(Number.isSafeInteger(startupWaitMs) && startupWaitMs >= 30_000, 'Invalid packaged startup wait');
  const deadline = Date.now() + startupWaitMs;
  for (;;) {
    const state = await page.evaluate(() => window.devflowDesktop?.getBackendStatus());
    if (state?.phase === 'ready') {
      assert.ok(state.capabilities.includes('desktop.owner_watch'));
      assert.ok(Number.isSafeInteger(state.startupElapsedMs) && state.startupElapsedMs >= 0);
      console.log(JSON.stringify({ packaged_startup_elapsed_ms: state.startupElapsedMs }));
      break;
    }
    assert.ok(Date.now() < deadline, `Packaged backend readiness failed: ${JSON.stringify(state)}`);
    await page.waitForTimeout(100);
  }
  return page;
}
async function close() {
  const closing = application.close();
  const confirmation = page.locator('dialog.app-native-dialog footer button').last();
  await confirmation.waitFor({ state: 'visible', timeout: 15_000 });
  await confirmation.click();
  await closing;
  application = undefined;
  page = undefined;
}
try {
  await cp(original, installed, { recursive: true, errorOnExist: true, force: false });
  const page = await launch();
  const facts = await application.evaluate(({ app }) => ({ packaged: app.isPackaged, appPath: app.getAppPath(), userData: app.getPath('userData'),
    child: process._getActiveHandles().find((item) => item.constructor.name === 'ChildProcess' && item.spawnargs?.includes('--owner-fd'))?.spawnfile }));
  assert.equal(facts.packaged, true);
  assert.equal(facts.appPath, path.join(installed, 'resources/app.asar'));
  assert.equal(path.resolve(facts.userData), path.resolve(profile));
  assert.equal(facts.child, path.join(installed, 'resources/backend-runtime/python/python.exe'));
  assert.equal(new URL(page.url()).origin, 'null');
  assert.ok(page.url().startsWith('devflow://app/'));
  assert.equal(await page.evaluate(() => typeof window.require), 'undefined');
  const images = await page.locator('img').evaluateAll((items) => items.map((item) => ({ loaded: item.complete && item.naturalWidth > 0, src: item.src })));
  assert.ok(images.length > 0 && images.every((image) => image.loaded), JSON.stringify(images));
  second = spawn(path.join(installed, 'DevFlow.exe'), [`--user-data-dir=${profile}`], { cwd: temporary, env, windowsHide: true, stdio: 'ignore' });
  const exit = await once(second, 'exit', { signal: AbortSignal.timeout(15_000) });
  assert.equal(exit[0], 0);
  second = undefined;
  assert.equal(page.isClosed(), false);
  await close();
  await launch();
  await close();
  await verifyWindowsPackage(installed, { expectedPayloadSha256: manifest.payload_sha256 });
  console.log(JSON.stringify({ verified: ['manifest_hashes', 'asar_allowlist', 'relocated_unicode_space_path', 'packaged_mode',
    'private_runtime', 'environment_isolation', 'loaded_renderer_assets', 'single_instance', 'managed_exit', 'same_profile_restart', 'unchanged_installation'],
    package_payload_sha256: manifest.payload_sha256, backend: manifest.backend }));
} finally {
  if (second && second.exitCode === null) { const exited = once(second, 'exit'); second.kill(); await exited; }
  if (application) await close();
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  assert.ok(path.basename(temporary).startsWith('devflow-packaged-'));
  await rm(temporary, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
