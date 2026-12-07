import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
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
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-artifacts-ui-'));
const text = 'a'.repeat(16_383) + '\u{1f600}' + '<script>window.injected=true</script>\nTest output \u4e2d';
const state = questionState();
const artifacts = ['Process output', 'Validation evidence', 'Other projection'].map((name, index) => ({
  id: `projection_${index}`, run_id: state.selection.runId, kind: index ? 'validation' : 'process_output',
  content_hash: createHash('sha256').update(text).digest('hex'), size: Buffer.byteLength(text),
  created_at: '2026-12-07T00:00:00Z', classification: 'redacted_projection', source_artifact_id: `source_${index}`,
  projection_rule_version: 1, display_name: name,
}));
codec.validateResponse('getRun', 200, state.snapshot);
codec.validateResponse('listArtifacts', 200, { items: artifacts, next_cursor: null });
let server;
let browser;
let page;
const errors = [];
try {
  await build({ root: desktop, build: { outDir: temporary, emptyOutDir: false,
    rollupOptions: { input: path.join(desktop, 'tests/ui/run-artifacts.html') } } });
  server = await preview({ root: desktop, build: { outDir: temporary }, preview: { host: '127.0.0.1', port: 0 },
    plugins: [{ name: 'artifact-fixture', configurePreviewServer(instance) {
      instance.middlewares.use('/__artifacts', (_request, response) => {
        response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ state, artifacts, text }));
      });
    } }] });
  const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
  browser = await chromium.launch({ channel: process.env.DEVFLOW_BROWSER_CHANNEL || 'msedge', headless: true });
  page = await browser.newPage({ viewport: { width: 1365, height: 1000 } });
  page.setDefaultTimeout(15_000);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(`http://127.0.0.1:${server.httpServer.address().port}/tests/ui/run-artifacts.html`);
  await page.getByRole('heading', { name: 'Task records' }).waitFor();
  assert.equal(await page.getByRole('tab', { name: 'Outputs', exact: true }).count(), 0);
  assert.deepEqual(await page.evaluate(() => window.artifactPreview.calls), []);
  await page.evaluate(() => window.artifactPreview.setEnabled(true));
  await page.getByRole('tab', { name: 'Outputs', exact: true }).click();
  await page.getByText('Process output', { exact: true }).waitFor();
  assert.equal(await page.evaluate(() => window.artifactPreview.calls.length), 1);
  assert.deepEqual(await page.evaluate(() => window.artifactPreview.reads), []);
  await page.getByText('Artifact source', { exact: true }).first().click();
  await page.getByText('source_0', { exact: true }).waitFor();
  await page.getByRole('button', { name: 'View content', exact: true }).first().click();
  const content = page.getByRole('region', { name: 'Projection content', exact: true });
  await content.getByText(`Characters 1–16384 / ${[...text].length}`, { exact: true }).waitFor();
  assert.equal(await content.locator('pre').innerText(), [...text].slice(0, 16384).join(''));
  await content.getByRole('button', { name: 'Next page', exact: true }).click();
  await content.getByText(`Characters 16385–${[...text].length} / ${[...text].length}`, { exact: true }).waitFor();
  assert.equal(await content.locator('pre').innerText(), [...text].slice(16384).join(''));
  assert.equal(await page.evaluate(() => window.injected), undefined);
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'run-artifacts-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 375, height: 812 });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: path.join(output, 'run-artifacts-mobile.png'), fullPage: true });
  await page.evaluate(() => { window.artifactPreview.control.wrongRule = true; });
  await page.getByRole('button', { name: 'View content', exact: true }).click();
  await content.getByText('Content could not be read', { exact: true }).waitFor();
  assert.equal(await content.locator('pre').innerText(), '');
  assert.equal(await content.count(), 1);
  await page.evaluate(() => { window.artifactPreview.control.wrongRule = false; });
  await content.getByRole('button', { name: 'Reload content', exact: true }).click();
  await content.getByText(`Characters 1–16384 / ${[...text].length}`, { exact: true }).waitFor();
  const pagination = page.locator('.run-facts-pagination');
  await pagination.getByRole('button', { name: 'Next page', exact: true }).click();
  await page.getByText('Other projection', { exact: true }).waitFor();
  assert.equal(await content.count(), 0);
  assert.equal(await pagination.getByRole('button', { name: 'Next page', exact: true }).isDisabled(), true);
  await pagination.getByRole('button', { name: 'Back to first page', exact: true }).click();
  await page.getByText('Process output', { exact: true }).waitFor();
  await page.evaluate(() => { window.artifactPreview.control.delayContent = true; });
  await page.getByRole('button', { name: 'View content', exact: true }).first().click();
  await content.getByText('Reading content', { exact: true }).waitFor();
  await page.getByRole('tab', { name: 'Overview', exact: true }).click();
  await page.evaluate(() => { window.artifactPreview.control.delayContent = false; window.artifactPreview.control.finishContent(); });
  assert.equal(await content.count(), 0);
  await page.getByRole('tab', { name: 'Outputs', exact: true }).click();
  await page.getByText('Process output', { exact: true }).waitFor();
  await page.evaluate(() => { window.artifactPreview.control.fail = true; });
  await pagination.getByRole('button', { name: 'Refresh lists', exact: true }).click();
  await pagination.getByText('Records could not be read', { exact: true }).waitFor();
  await page.evaluate(() => { window.artifactPreview.control.fail = false; });
  await pagination.getByRole('button', { name: 'Refresh lists', exact: true }).click();
  await page.getByText('Process output', { exact: true }).waitFor();
  await page.evaluate(() => { window.artifactPreview.control.delayList = true; });
  await pagination.getByRole('button', { name: 'Refresh lists', exact: true }).click();
  await pagination.getByText('Reading records', { exact: true }).waitFor();
  await page.evaluate(() => window.artifactPreview.setEnabled(false));
  await page.getByRole('tab', { name: 'Outputs', exact: true }).waitFor({ state: 'detached' });
  await page.evaluate(() => { window.artifactPreview.control.delayList = false; window.artifactPreview.control.finishList(); });
  assert.equal(await page.getByText('Process output', { exact: true }).count(), 0);
  await page.evaluate(() => { window.artifactPreview.setEnabled(true); return window.artifactPreview.language('zh-CN'); });
  await page.getByRole('tab', { name: '产物', exact: true }).click();
  await page.getByText('Process output', { exact: true }).waitFor();
  await page.evaluate(() => { const next = structuredClone(window.artifactPreview.fixture.state); next.stale = true;
    window.artifactPreview.setState(next); document.documentElement.dataset.theme = 'dark'; });
  await page.getByText('Process output', { exact: true }).waitFor({ state: 'detached' });
  assert.equal(await pagination.getByRole('button', { name: '刷新列表', exact: true }).isDisabled(), true);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.deepEqual(errors, []);
  console.log('Artifact browser passed: explicit capability, bounded list/content pages, lazy single preview, escaped Unicode, source metadata, rule mismatch refusal, retries, stale/revoked and late-read isolation, desktop/mobile.');
} catch (error) {
  await mkdir(output, { recursive: true });
  await page?.screenshot({ path: path.join(output, 'run-artifacts-failure.png') }).catch(() => undefined);
  throw error;
} finally {
  await browser?.close();
  if (server) await new Promise((resolve) => server.httpServer.close(resolve));
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  assert.ok(path.basename(temporary).startsWith('devflow-artifacts-ui-'));
  await rm(temporary, { recursive: true, force: true });
}
