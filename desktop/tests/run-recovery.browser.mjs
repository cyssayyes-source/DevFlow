import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { createServer } from 'vite';
import { recoveryState, laterRecoveryPage } from './run-recovery-fixtures.mjs';
import { codec } from './human-interaction-fixtures.mjs';

const require = createRequire(import.meta.url);
const desktop = fileURLToPath(new URL('../', import.meta.url));
const output = path.resolve(desktop, '../output/playwright');
const initial = recoveryState();
const fixtures = { initial, later: laterRecoveryPage(initial) };
const server = await createServer({ root: desktop, server: { host: '127.0.0.1', port: 0, strictPort: false },
  plugins: [{ name: 'run-recovery-fixtures', configureServer(instance) {
    instance.middlewares.use('/__run-recovery', (_request, response) => {
      response.setHeader('Content-Type', 'application/json'); response.setHeader('Cache-Control', 'no-store');
      response.end(JSON.stringify(fixtures));
    });
  } }] });
let browser;
try {
  await server.listen();
  const address = server.httpServer.address();
  if (process.argv.includes('--serve')) {
    console.log(`Recovery preview: http://127.0.0.1:${address.port}/tests/ui/run-recovery.html`);
    await new Promise((resolve) => { process.once('SIGINT', resolve); process.once('SIGTERM', resolve); });
  } else {
    const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
    browser = await chromium.launch({ headless: true, ...(process.env.DEVFLOW_BROWSER_CHANNEL ? { channel: process.env.DEVFLOW_BROWSER_CHANNEL } : {}) });
    const page = await browser.newPage({ viewport: { width: 1365, height: 1080 } });
    page.setDefaultTimeout(15_000); page.setDefaultNavigationTimeout(20_000);
    const failures = [];
    page.on('pageerror', (error) => { failures.push(error.message); console.error(error.message); });
    await page.goto(`http://127.0.0.1:${address.port}/tests/ui/run-recovery.html`);
    await page.getByRole('heading', { name: 'Recovery', exact: true }).waitFor();
    await page.getByText('Task controls are unavailable', { exact: true }).waitFor();
    const submit = page.getByRole('button', { name: 'Submit assessment', exact: true });
    assert.equal(await submit.isDisabled(), true);
    const call = page.getByRole('combobox', { name: 'Call to assess', exact: true });
    const judgment = page.getByRole('combobox', { name: 'User judgment', exact: true });
    const explanation = page.getByRole('textbox', { name: 'Assessment explanation', exact: true });
    const reference = page.getByRole('textbox', { name: 'Evidence reference 1', exact: true });
    await call.selectOption('call_unknown');
    await judgment.selectOption('completed');
    await reference.fill('evidence_original');
    await page.getByRole('button', { name: 'Add reference', exact: true }).click();
    await page.getByRole('textbox', { name: 'Evidence reference 2', exact: true }).fill('evidence_second');
    const text = '<img src=x onerror="window.injected=true">\nObserved changes; complete result remains for the server to verify.';
    await explanation.fill(text);
    await page.evaluate(() => window.recoveryPreview.setAvailable(true));
    await submit.click();
    await page.getByText('Submission outcome is unknown. Draft retained', { exact: true }).waitFor();
    assert.equal(await explanation.isDisabled(), true);
    await page.evaluate(() => window.recoveryPreview.setMounted(false));
    await page.getByRole('heading', { name: 'Recovery', exact: true }).waitFor({ state: 'hidden' });
    await page.evaluate(() => window.recoveryPreview.setMounted(true));
    await page.getByRole('heading', { name: 'Recovery', exact: true }).waitFor();
    assert.equal(await explanation.inputValue(), text);
    assert.equal(await judgment.inputValue(), 'completed');
    await page.evaluate(() => window.recoveryPreview.setReply('not_sent'));
    await page.getByRole('button', { name: 'Retry original request', exact: true }).click();
    const requests = await page.evaluate(() => window.recoveryPreview.calls);
    assert.deepEqual(requests[1].request, requests[0].request);
    assert.equal(await explanation.isDisabled(), true);
    assert.equal(await page.evaluate(() => window.injected), undefined);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await mkdir(output, { recursive: true });
    await page.screenshot({ path: path.join(output, 'run-recovery-unknown-desktop.png'), fullPage: true });
    await page.evaluate(() => window.recoveryPreview.setReply('accepted'));
    await page.getByRole('button', { name: 'Retry original request', exact: true }).click();
    await page.getByText('Received. Awaiting task state update', { exact: true }).waitFor();
    assert.equal(await explanation.inputValue(), text);
    await page.evaluate(() => {
      const value = structuredClone(window.recoveryPreview.fixtures.initial);
      value.snapshot.run = structuredClone(window.recoveryPreview.calls.at(-1).result.receipt);
      window.recoveryPreview.setState(value);
    });
    await page.waitForFunction(() => document.querySelector('textarea').value === '');
    await page.getByRole('button', { name: 'Next page', exact: true }).click();
    await call.selectOption('call_later_page');
    assert.deepEqual(await page.evaluate(() => window.recoveryPreview.pageCalls.map((request) => request.direction)), ['first', 'next']);
    await judgment.selectOption('stopped'); await reference.fill('evidence_verified_stop');
    await explanation.fill('Stopped evidence is submitted for server validation.');
    await page.evaluate(() => window.recoveryPreview.setReply('rejected'));
    await submit.click();
    await page.getByText('Request rejected. Draft retained', { exact: true }).waitFor();
    assert.equal(await explanation.inputValue(), 'Stopped evidence is submitted for server validation.');
    await page.setViewportSize({ width: 375, height: 812 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.screenshot({ path: path.join(output, 'run-recovery-rejected-mobile.png'), fullPage: true });
    await page.evaluate(() => {
      const value = structuredClone(window.recoveryPreview.fixtures.initial);
      value.snapshot.run.version += 10; value.snapshot.run.last_event_seq += 10;
      window.recoveryPreview.setState(value);
    });
    await submit.click();
    await page.getByRole('alert').getByText('Call records changed; select the call again', { exact: true }).waitFor();
    await call.selectOption('call_unknown');
    await page.getByRole('combobox', { name: 'Recovery intent', exact: true }).selectOption('finish_failed');
    await page.evaluate(() => {
      const value = structuredClone(window.recoveryPreview.fixtures.initial);
      value.snapshot.run.version += 10; value.snapshot.run.last_event_seq += 10;
      value.stale = true; value.connection = 'blocked'; window.recoveryPreview.setState(value);
    });
    const finish = page.getByRole('button', { name: 'Request termination', exact: true });
    assert.equal(await finish.isDisabled(), true);
    await page.evaluate(() => {
      const value = structuredClone(window.recoveryPreview.fixtures.initial);
      value.snapshot.run.version += 10; value.snapshot.run.last_event_seq += 10;
      window.recoveryPreview.setState(value); window.recoveryPreview.setReply('accepted');
    });
    await finish.click();
    await page.getByText('Received. Awaiting task state update', { exact: true }).waitFor();
    const finalCalls = await page.evaluate(() => window.recoveryPreview.calls);
    assert.deepEqual(finalCalls.at(-1).request.body, { action: 'finish_failed', expected_run_version: initial.snapshot.run.version + 10,
      explanation: 'Stopped evidence is submitted for server validation.' });
    assert.equal(finalCalls.at(-1).result.receipt.status, 'recovering');
    for (const { request, result } of finalCalls) {
      codec.validateRequest({ operation: 'recoverRun', id: request.runId, idempotencyKey: request.idempotencyKey, body: request.body });
      if (result?.outcome === 'accepted') codec.validateResponse('recoverRun', result.status, result.receipt);
    }
    await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; return window.recoveryPreview.language('zh-CN'); });
    await page.getByRole('heading', { name: '恢复处理', exact: true }).waitFor();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.screenshot({ path: path.join(output, 'run-recovery-finish-dark-mobile.png'), fullPage: true });
    assert.deepEqual(failures, []);
    console.log('Recovery browser passed: frozen request/receipt parity, paged call selection, escaped content, unknown key/body retention across remount, receipt revision, rejected draft, stale gate, termination intent and desktop/mobile/dark.');
  }
} finally { await browser?.close(); await server.close(); }
