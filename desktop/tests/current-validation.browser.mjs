import assert from 'node:assert/strict';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { build, preview } from 'vite';
import { codec, questionState } from './human-interaction-fixtures.mjs';

const require = createRequire(import.meta.url);
const desktop = fileURLToPath(new URL('../', import.meta.url));
const output = path.resolve(desktop, '../output/playwright');
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-validation-ui-'));
const state = questionState();
const record = { id: 'historical_validation', run_id: state.selection.runId, call_id: null,
  observed_result: 'passed', scope_hash: 'a'.repeat(64), environment_hash: 'b'.repeat(64),
  recorded_at: '2026-12-05T00:00:00Z', result_ref: 'private_result_reference' };
state.snapshot.run.validation_status = 'passed';
state.snapshot.validation_records = [record];
const current = { run_id: state.selection.runId, current_validation_status: 'inconclusive', as_of: '2026-12-07T00:00:00Z',
  scope_hash: 'c'.repeat(64), environment_hash: null,
  reasons: ['Workspace scope has changed', '<script>window.injected=true</script>'], records: [record], next_cursor: 'main_cursor' };
const next = { ...current, current_validation_status: 'failed', as_of: '2026-12-07T00:00:01Z',
  scope_hash: 'd'.repeat(64), environment_hash: 'e'.repeat(64), reasons: ['Latest inspection failed'],
  records: [{ ...record, id: 'latest_validation', observed_result: 'failed', scope_hash: 'd'.repeat(64), recorded_at: '2026-12-07T00:00:01Z' }], next_cursor: null };
codec.validateResponse('getRun', 200, state.snapshot);
for (const body of [current, next]) codec.validateResponse('getCurrentValidation', 200, body);
let server;
let browser;
let page;
const errors = [];
try {
  await build({ root: desktop, build: { outDir: temporary, emptyOutDir: false,
    rollupOptions: { input: path.join(desktop, 'tests/ui/current-validation.html') } } });
  server = await preview({ root: desktop, build: { outDir: temporary }, preview: { host: '127.0.0.1', port: 0 },
    plugins: [{ name: 'validation-fixture', configurePreviewServer(instance) {
      instance.middlewares.use('/__validation', (_request, response) => {
        response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ state, current, next }));
      });
    } }] });
  const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
  browser = await chromium.launch({ channel: process.env.DEVFLOW_BROWSER_CHANNEL || 'msedge', headless: true });
  page = await browser.newPage({ viewport: { width: 1365, height: 1000 } });
  page.setDefaultTimeout(15_000);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/tests/ui/current-validation.html`);
  await page.getByRole('heading', { name: 'Task records' }).waitFor();
  assert.equal(await page.getByRole('tab', { name: 'Current applicability', exact: true }).count(), 0);
  assert.deepEqual(await page.evaluate(() => window.validationPreview.calls), []);
  await page.evaluate(() => window.validationPreview.setEnabled(true));
  await page.getByRole('tab', { name: 'Current applicability', exact: true }).click();
  const currentPanel = page.getByRole('region', { name: 'Current applicability', exact: true });
  await currentPanel.getByText('Workspace scope has changed', { exact: true }).waitFor();
  assert.equal(await page.evaluate(() => window.validationPreview.calls.length), 1);
  assert.equal(await currentPanel.getByText('Historical validation status: Validation passed', { exact: true }).count(), 1);
  assert.equal(await currentPanel.getByText('Validation inconclusive', { exact: true }).count(), 1);
  assert.equal(await currentPanel.getByText(current.as_of, { exact: true }).count(), 1);
  assert.equal(await currentPanel.getByText('<script>window.injected=true</script>', { exact: true }).count(), 1);
  assert.equal(await page.evaluate(() => window.injected), undefined);
  assert.equal(await page.getByText('private_result_reference', { exact: true }).count(), 0);
  assert.equal(await currentPanel.getByRole('button', { name: 'View content' }).count(), 0);
  assert.deepEqual(await page.evaluate(() => window.validationPreview.reads), []);
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'current-validation-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 375, height: 812 });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: path.join(output, 'current-validation-mobile.png'), fullPage: true });
  const pagination = page.locator('.run-facts-pagination');
  await pagination.getByRole('button', { name: 'Next page', exact: true }).click();
  await currentPanel.getByText('Latest inspection failed', { exact: true }).waitFor();
  assert.equal(await currentPanel.getByText('historical_validation', { exact: true }).count(), 0);
  assert.equal(await currentPanel.getByText(current.as_of, { exact: true }).count(), 0);
  assert.equal(await currentPanel.getByText('latest_validation', { exact: true }).count(), 1);
  assert.equal(await currentPanel.getByText('Historical validation status: Validation passed', { exact: true }).count(), 1);
  assert.equal(await pagination.getByRole('button', { name: 'Next page', exact: true }).isDisabled(), true);
  await pagination.getByRole('button', { name: 'Back to first page', exact: true }).click();
  await currentPanel.getByText('Workspace scope has changed', { exact: true }).waitFor();
  await page.evaluate(() => { window.validationPreview.control.fail = true; });
  await pagination.getByRole('button', { name: 'Refresh lists', exact: true }).click();
  await currentPanel.getByText('Records could not be read', { exact: true }).waitFor();
  assert.equal(await currentPanel.getByText('Validation inconclusive', { exact: true }).count(), 0);
  assert.equal(await currentPanel.getByText('historical_validation', { exact: true }).count(), 0);
  assert.equal(await pagination.getByRole('button', { name: 'Next page', exact: true }).isDisabled(), true);
  await page.evaluate(() => { window.validationPreview.control.fail = false; window.validationPreview.control.empty = true; });
  await pagination.getByRole('button', { name: 'Refresh lists', exact: true }).click();
  await currentPanel.getByText('No validation records', { exact: true }).waitFor();
  await currentPanel.getByText('Validation not run', { exact: true }).waitFor();
  await page.evaluate(() => { window.validationPreview.control.empty = false; window.validationPreview.control.delay = true; });
  await pagination.getByRole('button', { name: 'Refresh lists', exact: true }).click();
  await currentPanel.getByText('Reading records', { exact: true }).waitFor();
  assert.equal(await currentPanel.getByText('Validation not run', { exact: true }).count(), 0);
  await page.evaluate(() => window.validationPreview.setEnabled(false));
  await page.getByRole('tab', { name: 'Current applicability', exact: true }).waitFor({ state: 'detached' });
  await page.evaluate(() => { window.validationPreview.control.delay = false; window.validationPreview.control.finish(); });
  assert.equal(await currentPanel.count(), 0);
  await page.evaluate(() => window.validationPreview.setEnabled(true));
  await page.getByRole('tab', { name: 'Current applicability', exact: true }).click();
  await currentPanel.getByText('Workspace scope has changed', { exact: true }).waitFor();
  await page.evaluate(() => { const next = structuredClone(window.validationPreview.fixture.state); next.stale = true; window.validationPreview.setState(next); });
  await currentPanel.getByText('Current applicability is unavailable', { exact: true }).waitFor();
  assert.equal(await currentPanel.getByText('Validation inconclusive', { exact: true }).count(), 0);
  assert.equal(await pagination.getByRole('button', { name: 'Refresh lists', exact: true }).isDisabled(), true);
  await page.evaluate(() => { window.validationPreview.setState(window.validationPreview.fixture.state); });
  await currentPanel.getByText('Workspace scope has changed', { exact: true }).waitFor();
  await page.getByRole('tab', { name: 'Validation records', exact: true }).click();
  await page.getByText('historical_validation', { exact: true }).waitFor();
  assert.equal(await page.getByText('Historical validation status: Validation passed', { exact: true }).count(), 1);
  await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; return window.validationPreview.language('zh-CN'); });
  await page.getByRole('tab', { name: '当前适用性', exact: true }).click();
  await page.getByText('Workspace scope has changed', { exact: true }).waitFor();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: path.join(output, 'current-validation-dark-mobile.png'), fullPage: true });
  assert.deepEqual(await page.evaluate(() => window.validationPreview.reads), []);
  assert.deepEqual(errors, []);
  console.log('Current validation browser passed: independent capability, historical/current separation, per-page timestamps and fingerprints, escaped reasons, no result_ref reads, failure/empty/loading/stale/revocation, bounded paging, desktop/mobile and translations.');
} catch (error) {
  await mkdir(output, { recursive: true });
  await page?.screenshot({ path: path.join(output, 'current-validation-failure.png') }).catch(() => undefined);
  throw error;
} finally {
  await browser?.close();
  if (server) await new Promise((resolve) => server.httpServer.close(resolve));
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  assert.ok(path.basename(temporary).startsWith('devflow-validation-ui-'));
  await rm(temporary, { recursive: true, force: true });
}
