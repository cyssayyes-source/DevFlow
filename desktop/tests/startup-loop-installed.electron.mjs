import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdtemp, realpath, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { verifyWindowsPackage } from '../scripts/verify-windows-package.mjs';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
assert.equal(process.argv.length, 3, 'Pass the generated immutable package directory');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const original = await realpath(process.argv[2]);
assert.equal(path.dirname(original), path.join(desktop, 'release'));
const { manifest } = await verifyWindowsPackage(original);
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-startup-loop-'));
const profile = path.join(temporary, 'profile');
const errors = [];
let application;
let passed = false;

try {
  const env = { ...process.env };
  delete env.DEVFLOW_RENDERER_URL;
  delete env.ELECTRON_RUN_AS_NODE;
  application = await electron.launch({ executablePath: path.join(original, 'DevFlow.exe'),
    args: [`--user-data-dir=${profile}`], cwd: temporary, env, timeout: 30_000 });
  const page = await application.firstWindow();
  page.on('pageerror', (error) => errors.push(error.message));
  await page.locator('canvas').waitFor({ state: 'visible', timeout: 15_000 });
  const initialFrame = await page.locator('canvas').evaluate((canvas) => canvas.toDataURL());
  await page.waitForTimeout(7_600);
  const status = await page.evaluate(() => window.devflowDesktop.getBackendStatus());
  assert.notEqual(status.phase, 'ready', 'Fixture connected before the full startup cycle was observed');
  assert.equal(await page.locator('canvas').count(), 1, 'Startup animation disappeared before backend readiness');
  const currentFrame = await page.locator('canvas').evaluate((canvas) => canvas.toDataURL());
  assert.notEqual(currentFrame, initialFrame, 'Startup animation did not change across a complete cycle');
  assert.equal(await page.getByRole('button', { name: '设置', exact: true }).count(), 0,
    'Workbench appeared before backend readiness');
  await page.screenshot({ path: path.join(desktop, '../output/playwright/startup-loop-installed.png') });
  assert.deepEqual(errors, []);
  passed = true;
  console.log(JSON.stringify({ elapsedMs: Math.round(performance.now()), payloadSha256: manifest.payload_sha256,
    backendPhase: status.phase, verified: ['packaged_electron', 'unready_startup_screen', 'animation_cycles',
      'workbench_gated'] }));
} finally {
  if (application) {
    await application.evaluate(({ dialog, app }) => {
      dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false });
      app.quit();
    }).catch(() => undefined);
    await application.waitForEvent('close', { timeout: 30_000 }).catch(async () => {
      await application?.close().catch(() => undefined);
    });
  }
  if (passed) {
    assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
    assert.ok(path.basename(temporary).startsWith('devflow-startup-loop-'));
    await rm(temporary, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  } else {
    console.error(`Startup loop fixture retained at ${temporary}`);
  }
}
