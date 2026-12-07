import assert from 'node:assert/strict';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { build, preview } from 'vite';
import { runActionState } from './run-actions-fixtures.mjs';
import { codec } from './human-interaction-fixtures.mjs';

const require = createRequire(import.meta.url);
const desktop = fileURLToPath(new URL('../', import.meta.url));
const output = path.resolve(desktop, '../output/playwright');
const fixtures = { active: runActionState(), paused: runActionState('running', 'paused'),
  recovering: runActionState('recovery_required', 'paused'), terminal: runActionState('cancelled'), second: runActionState() };
fixtures.second.selection.runId = fixtures.second.snapshot.run.id = 'run_second';
fixtures.second.snapshot.messages.items.forEach((message) => { message.run_id = 'run_second'; });
for (const state of Object.values(fixtures)) codec.validateResponse('getRun', 200, state.snapshot);
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-run-actions-'));
let server, browser;
try {
  await build({ root: desktop, build: { outDir: temporary, emptyOutDir: false,
    rollupOptions: { input: path.join(desktop, 'tests/ui/run-actions.html') } } });
  server = await preview({ root: desktop, build: { outDir: temporary }, preview: { host: '127.0.0.1', port: 0 },
    plugins: [{ name: 'run-actions-fixtures', configurePreviewServer(instance) {
      instance.middlewares.use('/__run-actions', (_request, response) => {
        response.setHeader('Content-Type', 'application/json'); response.setHeader('Cache-Control', 'no-store');
        response.end(JSON.stringify(fixtures));
      });
    } }] });
  const address = server.httpServer.address();
  if (process.argv.includes('--serve')) {
    console.log(`Task actions preview: http://127.0.0.1:${address.port}/tests/ui/run-actions.html`);
    await new Promise((resolve) => { process.once('SIGINT', resolve); process.once('SIGTERM', resolve); });
  } else {
    const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
    browser = await chromium.launch({ headless: true, ...(process.env.DEVFLOW_BROWSER_CHANNEL ? { channel: process.env.DEVFLOW_BROWSER_CHANNEL } : {}) });
    const page = await browser.newPage({ viewport: { width: 1365, height: 1000 } });
    page.setDefaultTimeout(15_000); page.setDefaultNavigationTimeout(20_000);
    const failures = [];
    page.on('pageerror', (error) => { failures.push(error.message); console.error(error.message); });
    await page.goto(`http://127.0.0.1:${address.port}/tests/ui/run-actions.html`);
    await page.getByRole('heading', { name: 'Task actions' }).waitFor();
    await page.getByText('Task controls are unavailable', { exact: true }).waitFor();
    assert.equal(await page.getByRole('button', { name: 'Pause', exact: true }).isDisabled(), true);
    const guidance = page.getByRole('textbox', { name: 'Guidance' });
    const text = '<img src=x onerror="window.injected=true">\nKeep user changes.';
    await guidance.fill(text);
    assert.equal(await page.evaluate(() => window.runActionsPreview.calls.length), 0);
    await page.evaluate(() => window.runActionsPreview.setAvailable(true));
    await page.getByRole('button', { name: 'Pause', exact: true }).click();
    await page.getByText('Operation outcome pending confirmation', { exact: true }).waitFor();
    assert.equal(await page.getByText('Not paused', { exact: true }).count(), 0);
    await page.getByRole('button', { name: 'Submit guidance', exact: true }).click();
    assert.equal(await guidance.isDisabled(), true);
    await page.evaluate(() => window.runActionsPreview.setMounted(false));
    await page.getByRole('heading', { name: 'Task actions' }).waitFor({ state: 'hidden' });
    await page.evaluate(() => window.runActionsPreview.setMounted(true));
    await page.getByRole('heading', { name: 'Task actions' }).waitFor();
    assert.equal(await guidance.inputValue(), text);
    await page.evaluate(() => window.runActionsPreview.setReply('not_sent'));
    await page.locator('.run-actions form').getByRole('button', { name: 'Retry original request' }).click();
    const calls = await page.evaluate(() => window.runActionsPreview.calls);
    assert.deepEqual(calls[2].request, calls[1].request);
    assert.equal(await guidance.isDisabled(), true);
    assert.equal(await page.evaluate(() => window.injected), undefined);
    await mkdir(output, { recursive: true });
    await page.screenshot({ path: path.join(output, 'run-actions-unknown-desktop.png'), fullPage: true });
    await page.evaluate(() => {
      const value = structuredClone(window.runActionsPreview.fixtures.paused);
      value.stale = true; value.connection = 'blocked'; value.error = 'STORAGE_UNAVAILABLE';
      window.runActionsPreview.setState(value); window.runActionsPreview.setReply('accepted');
    });
    assert.equal(await page.getByRole('button', { name: 'Continue', exact: true }).isDisabled(), true);
    assert.equal(await page.getByRole('button', { name: 'Cancel task', exact: true }).isDisabled(), false);
    await page.getByRole('button', { name: 'Cancel task', exact: true }).click();
    await page.getByText('Received. Awaiting task state update', { exact: true }).waitFor();
    await page.getByText('Paused', { exact: true }).waitFor();
    await page.setViewportSize({ width: 375, height: 812 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.screenshot({ path: path.join(output, 'run-actions-stale-mobile.png'), fullPage: true });
    await page.evaluate(() => window.runActionsPreview.setState(window.runActionsPreview.fixtures.recovering));
    await page.getByRole('button', { name: 'Recheck', exact: true }).click();
    await page.evaluate(() => window.runActionsPreview.setState(window.runActionsPreview.fixtures.terminal));
    assert.equal(await page.getByRole('button', { name: 'Create retry task', exact: true }).count(), 0);
    assert.equal(await page.getByText('run_generated_retry', { exact: true }).count(), 0);
    await page.screenshot({ path: path.join(output, 'run-actions-c67-retry-mobile.png'), fullPage: true });
    await page.evaluate(() => { window.runActionsPreview.setState(window.runActionsPreview.fixtures.second); window.runActionsPreview.setReply('rejected'); });
    await guidance.fill('  \n');
    await page.getByRole('button', { name: 'Submit guidance', exact: true }).click();
    await page.getByText('Enter guidance', { exact: true }).waitFor();
    await guidance.fill('a'.repeat(16385));
    await page.getByRole('button', { name: 'Submit guidance', exact: true }).click();
    await page.getByText('Guidance exceeds the size limit; draft retained', { exact: true }).waitFor();
    await guidance.fill('Review the failing test only.');
    await page.getByRole('button', { name: 'Submit guidance', exact: true }).click();
    await page.getByText('Request rejected. Draft retained', { exact: true }).waitFor();
    assert.equal(await guidance.inputValue(), 'Review the failing test only.');
    await page.evaluate(() => window.runActionsPreview.setShowGuidance(false));
    await guidance.waitFor({ state: 'hidden' });
    assert.ok(await page.getByRole('button', { name: 'Pause', exact: true }).isVisible());
    await page.evaluate(() => window.runActionsPreview.setShowGuidance(true));
    assert.equal(await guidance.inputValue(), 'Review the failing test only.');
    await page.evaluate(() => {
      document.documentElement.dataset.theme = 'dark';
      return window.runActionsPreview.language('zh-CN');
    });
    await page.getByRole('heading', { name: '任务操作' }).waitFor();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.screenshot({ path: path.join(output, 'run-actions-dark-mobile.png'), fullPage: true });
    const finalCalls = await page.evaluate(() => window.runActionsPreview.calls);
    assert.ok(finalCalls.every((call) => call.operation !== 'retryRun'));
    for (const { operation, request, result } of finalCalls) {
      codec.validateRequest({ operation, id: request.runId, idempotencyKey: request.idempotencyKey, body: request.body });
      if (result?.outcome === 'accepted') codec.validateResponse(operation, result.status, result.receipt);
    }
    assert.deepEqual(failures, []);
    console.log('Run actions browser passed: frozen requests/receipts, unavailable gates, unknown key/body retention across remount, guidance limits/rejection, stale cancellation, recovery recheck, new Run retry refused without generation confirmation, escaped text and desktop/mobile/dark.');
  }
} finally {
  await browser?.close();
  if (server) await new Promise((resolve) => server.httpServer.close(resolve));
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  assert.ok(path.basename(temporary).startsWith('devflow-run-actions-'));
  await rm(temporary, { recursive: true, force: true });
}
