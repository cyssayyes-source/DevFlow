import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { createServer } from 'vite';
import { approvalState, codec, questionState, referenceApprovalState } from './human-interaction-fixtures.mjs';

const require = createRequire(import.meta.url);
const desktop = fileURLToPath(new URL('../', import.meta.url));
const output = path.resolve(desktop, '../output/playwright');
const fixtures = { question: questionState(), approval: approvalState(), reference: referenceApprovalState() };
const display = fixtures.approval.snapshot.approval.review.arguments_display;
assert.equal(display.mode, 'inline');
display.fields.push({ path: '/untrusted_text', value: { type: 'text', value: '<img src=x onerror="window.injected=true">' } },
  { path: '/redacted', value: { type: 'redacted', reason: 'credential' } });
codec.validateResponse('getRun', 200, fixtures.approval.snapshot);
const server = await createServer({ root: desktop, server: { host: '127.0.0.1', port: 0, strictPort: false },
  plugins: [{ name: 'hitl-fixtures', configureServer(instance) {
    instance.middlewares.use('/__hitl-fixtures', (_request, response) => {
      response.setHeader('Content-Type', 'application/json');
      response.setHeader('Cache-Control', 'no-store');
      response.end(JSON.stringify(fixtures));
    });
  } }] });
let browser;
try {
  await server.listen();
  const address = server.httpServer.address();
  if (process.argv.includes('--serve')) {
    console.log(`Contract preview: http://127.0.0.1:${address.port}/tests/ui/human-interaction.html`);
    await new Promise((resolve) => { process.once('SIGINT', resolve); process.once('SIGTERM', resolve); });
  } else {
  const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
  browser = await chromium.launch({ headless: true,
    ...(process.env.DEVFLOW_BROWSER_CHANNEL ? { channel: process.env.DEVFLOW_BROWSER_CHANNEL } : {}) });
  const page = await browser.newPage({ viewport: { width: 1365, height: 1050 } });
  page.setDefaultTimeout(15_000);
  page.setDefaultNavigationTimeout(20_000);
  const failures = [];
  page.on('pageerror', (error) => { failures.push(error.message); console.error(error.message); });
  await page.goto(`http://127.0.0.1:${address.port}/tests/ui/human-interaction.html`);
  await page.getByRole('heading', { name: 'Answer question' }).waitFor();
  assert.equal(await page.getByRole('radio', { checked: true }).count(), 0);
  await page.getByRole('button', { name: 'Submit answer', exact: true }).click();
  assert.equal(await page.locator('.hitl-error').count(), 6);
  await page.getByRole('textbox', { name: 'Repair scope' }).fill('Fix parser boundaries without changing existing user edits.');
  await page.getByRole('combobox', { name: 'Validation mode' }).selectOption('Focused tests');
  await page.getByRole('checkbox', { name: 'Unit', exact: true }).check();
  await page.getByRole('radio', { name: 'No', exact: true }).check();
  await page.getByRole('textbox', { name: 'Retry limit' }).fill('0');
  await page.getByRole('textbox', { name: 'Coverage threshold' }).fill('87.5');
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'human-interaction-question-desktop.png'), fullPage: true });
  await page.getByRole('button', { name: 'Submit answer', exact: true }).click();
  await page.getByText('Submission outcome is unknown. Draft retained', { exact: true }).waitFor();
  assert.equal(await page.getByRole('textbox', { name: 'Repair scope' }).isDisabled(), true);
  await page.evaluate(() => window.hitlPreview.setVisible(false));
  await page.getByRole('heading', { name: 'Answer question' }).waitFor({ state: 'hidden' });
  await page.evaluate(() => window.hitlPreview.setVisible(true));
  await page.getByRole('button', { name: 'Retry original request' }).click();
  const calls = await page.evaluate(() => window.hitlPreview.calls);
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[0], calls[1]);
  await page.evaluate(() => window.hitlPreview.setOutcome({ outcome: 'accepted', status: 202, receipt: {} }));
  await page.getByRole('button', { name: 'Retry original request' }).click();
  await page.getByText('Received. Awaiting task state update', { exact: true }).waitFor();
  assert.equal(await page.locator('.hitl-pause').textContent(), 'Paused');
  await page.setViewportSize({ width: 375, height: 812 });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  await page.screenshot({ path: path.join(output, 'human-interaction-question-mobile.png'), fullPage: true });
  await page.evaluate(() => window.hitlPreview.setState(window.hitlPreview.fixtures.approval));
  await page.getByRole('heading', { name: 'Tool approval' }).waitFor();
  assert.equal(await page.getByText('<img src=x onerror="window.injected=true">', { exact: true }).count(), 1);
  assert.equal(await page.evaluate(() => window.injected), undefined);
  assert.ok(await page.getByText('Redacted (Credential)', { exact: true }).isVisible());
  await page.screenshot({ path: path.join(output, 'human-interaction-approval-mobile.png'), fullPage: true });
  await page.evaluate(() => {
    const state = structuredClone(window.hitlPreview.fixtures.approval);
    state.snapshot.run.status = 'recovering';
    window.hitlPreview.setState(state);
  });
  assert.equal(await page.getByRole('button', { name: 'Approve this call' }).isDisabled(), true);
  await page.evaluate(() => window.hitlPreview.setState(window.hitlPreview.fixtures.reference));
  await page.getByText('Full arguments have not loaded. Approval is unavailable', { exact: true }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Approve this call' }).isDisabled(), true);
  assert.equal(await page.getByRole('button', { name: 'Deny', exact: true }).isEnabled(), true);
  await page.evaluate(() => {
    document.documentElement.dataset.theme = 'dark';
    window.hitlPreview.setState(window.hitlPreview.fixtures.approval);
    return window.hitlPreview.language('zh-CN');
  });
  await page.setViewportSize({ width: 1365, height: 1050 });
  await page.getByRole('heading', { name: '工具审批' }).waitFor();
  await page.screenshot({ path: path.join(output, 'human-interaction-approval-dark.png'), fullPage: true });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  assert.deepEqual(failures, []);
  console.log('HITL browser checks passed: all fields, invalid answers, unknown retry after remount, pause unchanged, reference/recovery gates, escaped content, English/Chinese and desktop/mobile/dark layouts.');
  }
} finally { await browser?.close(); await server.close(); }
