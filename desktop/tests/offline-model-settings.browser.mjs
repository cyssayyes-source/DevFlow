import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdtemp, mkdir, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build, preview } from 'vite';
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = fileURLToPath(new URL('../', import.meta.url)), output = path.resolve(desktop, '../output/playwright');
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-offline-model-ui-'));
let browser, server;
try {
  await build({ root: desktop, build: { outDir: temporary, emptyOutDir: false, rollupOptions: { input: path.join(desktop, 'tests/ui/offline-model-settings.html') } } });
  server = await preview({ root: desktop, build: { outDir: temporary }, preview: { host: '127.0.0.1', port: 0 } });
  browser = await chromium.launch({ channel: process.env.DEVFLOW_BROWSER_CHANNEL || 'msedge', headless: true });
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  const errors = []; page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(`${server.resolvedUrls.local[0]}tests/ui/offline-model-settings.html`);
  const section = page.getByRole('region', { name: 'Local semantic model' });
  await section.getByText('Not selected', { exact: true }).waitFor();
  await section.getByRole('button', { name: 'Choose directory', exact: true }).click();
  await section.getByRole('progressbar').waitFor();
  assert.equal(await section.getByRole('button', { name: 'Choose weights' }).isDisabled(), true);
  await section.getByRole('button', { name: 'Cancel operation' }).click();
  await section.getByText('Operation cancelled', { exact: true }).waitFor();
  await section.getByRole('button', { name: 'Choose weights' }).click();
  await section.getByRole('progressbar').waitFor();
  await page.evaluate(() => window.offlineFixture.finish());
  await section.getByText('Files verified', { exact: true }).waitFor();
  await page.evaluate(() => window.offlineFixture.update({ selection: { id: 'saved', directory: 'C:\\models\\' + 'long-directory-'.repeat(25), verifiedAt: '2026-12-08', verification: 'unverified' } }));
  await section.getByText('Verification required', { exact: true }).waitFor();
  await section.getByRole('button', { name: 'Verify again' }).click();
  await section.getByText('Files verified', { exact: true }).waitFor();
  await mkdir(output, { recursive: true });
  for (const width of [1280, 640, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await section.scrollIntoViewIfNeeded();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, `overflow at ${width}`);
    await page.screenshot({ path: path.join(output, `offline-model-${width}.png`), fullPage: true });
  }
  await section.getByText('Disabled', { exact: true }).waitFor();
  await section.getByRole('button', { name: 'Forget model location' }).click();
  await section.getByText('Not selected', { exact: true }).waitFor();
  await section.getByRole('button', { name: 'Download model', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Download local model' });
  await dialog.getByText('Internet download required, approximately 252 MB.', { exact: true }).waitFor();
  await page.screenshot({ path: path.join(output, 'offline-model-download-confirmation.png'), fullPage: true });
  assert.equal(await page.evaluate(() => window.offlineFixture.calls.some((value) => value.startsWith('download:'))), false);
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
  await section.getByRole('button', { name: 'Download model', exact: true }).click();
  await dialog.getByRole('button', { name: 'Confirm download' }).click();
  await section.getByRole('progressbar', { name: 'Model download progress' }).waitFor();
  await section.getByRole('button', { name: 'Cancel operation' }).click();
  await section.getByText('Operation cancelled', { exact: true }).waitFor();
  await section.getByRole('button', { name: 'Download model', exact: true }).click();
  await dialog.getByRole('button', { name: 'Confirm download' }).click();
  await section.getByRole('progressbar', { name: 'Model download progress' }).waitFor();
  await page.evaluate(() => window.offlineFixture.finish());
  await section.getByRole('alert').filter({ hasText: 'Model download failed. Retry is available.' }).waitFor();
  assert.deepEqual(await page.evaluate(() => window.offlineFixture.calls), ['directory', 'cancel:original-operation', 'weight_file', 'verify', 'forget',
    `download:${'a'.repeat(64)}`, 'cancel:download-operation', `download:${'a'.repeat(64)}`]);
  assert.deepEqual(errors, []);
  console.log('Offline model UI: selection, progress, cancel, reverify, forget and 1280/640/390 layouts passed; runtime stays disabled.');
} finally {
  await browser?.close(); await server?.close();
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  await rm(temporary, { recursive: true, force: true });
}
