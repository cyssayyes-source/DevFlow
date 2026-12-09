import assert from 'node:assert/strict';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { tmpdir } from 'node:os';
import { build, preview } from 'vite';
import { approvalState, codec, questionState, referenceApprovalState } from './human-interaction-fixtures.mjs';

const require = createRequire(import.meta.url);
const desktop = fileURLToPath(new URL('../', import.meta.url));
const output = path.resolve(desktop, '../output/playwright');
const projectionText = 'x'.repeat(16383) + '\u{1f600}' + '<img src=x onerror="window.injected=true">\n\u4e2d';
const fixtures = { question: questionState(), approval: approvalState(), reference: referenceApprovalState(), projectionText };
fixtures.textQuestion = questionState();
Object.assign(fixtures.textQuestion.snapshot.question, { question_id: 'question_text_only', allow_skip: false,
  response_schema: { type: 'object', additionalProperties: false, required: ['objective'], properties: {
    additional_context: { type: 'string', title: 'Additional context', minLength: 0, maxLength: 2000 },
    objective: { type: 'string', title: 'Specific objective', minLength: 1, maxLength: 2000 },
  } } });
fixtures.textQuestion.snapshot.run.blocking_question_id = 'question_text_only';
codec.validateResponse('getRun', 200, fixtures.textQuestion.snapshot);
fixtures.completeDisplay = { format: 'devflow.approval-display.v1',
  arguments_hash: fixtures.reference.snapshot.approval.review.arguments_hash,
  redaction_policy_version: fixtures.reference.snapshot.approval.review.redaction_policy_version, complete: true,
  containers: [{ path: '', type: 'object', size: 3 }, { path: '/empty', type: 'object', size: 0 }, { path: '/items', type: 'array', size: 105 }],
  fields: [{ path: '/credential', value: { type: 'redacted', reason: 'credential' } },
    ...Array.from({ length: 105 }, (_, index) => ({ path: `/items/${index}`, value: { type: 'text',
      value: index === 0 ? '<img src=x onerror="window.injected=true">\n中文😀' : `complete-item-${index}` } }))] };
Object.assign(fixtures.reference.snapshot.approval.review.arguments_display.content_ref,
  { size_bytes: Buffer.byteLength(projectionText), sha256: createHash('sha256').update(projectionText).digest('hex') });
codec.validateResponse('getRun', 200, fixtures.reference.snapshot);
const display = fixtures.approval.snapshot.approval.review.arguments_display;
assert.equal(display.mode, 'inline');
display.fields.push({ path: '/untrusted_text', value: { type: 'text', value: '<img src=x onerror="window.injected=true">' } },
  { path: '/redacted', value: { type: 'redacted', reason: 'credential' } });
codec.validateResponse('getRun', 200, fixtures.approval.snapshot);
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-hitl-ui-'));
let server;
let browser;
try {
  await build({ root: desktop, build: { outDir: temporary, emptyOutDir: false,
    rollupOptions: { input: path.join(desktop, 'tests/ui/human-interaction.html') } } });
  server = await preview({ root: desktop, build: { outDir: temporary }, preview: { host: '127.0.0.1', port: 0, strictPort: false },
  plugins: [{ name: 'hitl-fixtures', configurePreviewServer(instance) {
    instance.middlewares.use((_request, response, next) => {
      response.setHeader('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-src 'none'; frame-ancestors 'none'");
      next();
    });
    instance.middlewares.use('/__hitl-fixtures', (_request, response) => {
      response.setHeader('Content-Type', 'application/json');
      response.setHeader('Cache-Control', 'no-store');
      response.end(JSON.stringify(fixtures));
    });
  } }] });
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
  await page.evaluate(() => {
    window.hitlPreview.setState(window.hitlPreview.fixtures.textQuestion);
    window.hitlPreview.setOutcome({ outcome: 'accepted', status: 202, receipt: {} });
  });
  await page.getByRole('textbox', { name: 'Specific objective' }).fill('直接告诉我你是什么模型');
  await page.getByRole('button', { name: 'Submit answer', exact: true }).click();
  await page.getByText('Received. Awaiting task state update', { exact: true }).waitFor();
  const textCalls = await page.evaluate(() => window.hitlPreview.calls);
  assert.equal(textCalls.length, 1);
  assert.deepEqual(textCalls[0].body.values, { objective: '直接告诉我你是什么模型' });
  assert.equal(await page.getByRole('button', { name: 'Submit answer', exact: true }).isDisabled(), true);
  await page.evaluate(() => {
    window.hitlPreview.calls.length = 0;
    window.hitlPreview.setState(window.hitlPreview.fixtures.question);
    window.hitlPreview.setOutcome({ outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' });
  });
  await page.getByRole('textbox', { name: 'Repair scope' }).waitFor();
  assert.equal(await page.getByRole('radio', { checked: true }).count(), 0);
  await page.getByRole('button', { name: 'Submit answer', exact: true }).click();
  await page.locator('.hitl-error').first().waitFor();
  assert.equal(await page.locator('.hitl-error').count(), 6);
  await page.getByRole('textbox', { name: 'Repair scope' }).fill('Fix parser boundaries without changing existing user edits.');
  await page.getByRole('radiogroup', { name: 'Validation mode' }).getByRole('radio', { name: 'Focused tests', exact: true }).check();
  await page.getByRole('checkbox', { name: 'Unit', exact: true }).check();
  await page.getByRole('radio', { name: 'No', exact: true }).check();
  await page.getByRole('textbox', { name: 'Retry limit' }).fill('0');
  const threshold = page.getByRole('textbox', { name: 'Coverage threshold' });
  for (const value of ['1e-400', '0.100000000000000005']) {
    await threshold.fill(value);
    await page.getByRole('button', { name: 'Submit answer', exact: true }).click();
    assert.equal(await threshold.getAttribute('aria-invalid'), 'true');
    assert.equal(await threshold.inputValue(), value);
    assert.equal(await page.evaluate(() => window.hitlPreview.calls.length), 0);
  }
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
  await page.getByText('Reference argument approval is unavailable', { exact: true }).waitFor();
  await page.getByRole('button', { name: 'Next page' }).click();
  await page.getByText('<img src=x onerror="window.injected=true">\n\u4e2d', { exact: true }).waitFor();
  assert.equal(await page.evaluate(() => window.injected), undefined);
  assert.equal(await page.getByRole('button', { name: 'Next page' }).isDisabled(), true);
  assert.equal(await page.getByRole('button', { name: 'Previous page' }).isEnabled(), true);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  await page.screenshot({ path: path.join(output, 'projection-content-mobile.png'), fullPage: true });
  await page.getByRole('button', { name: 'Previous page' }).click();
  await page.waitForFunction(() => document.querySelector('.projection-text')?.textContent?.endsWith('\u{1f600}'));
  assert.equal(await page.getByRole('button', { name: 'Approve this call' }).isDisabled(), true);
  assert.equal(await page.getByRole('button', { name: 'Deny', exact: true }).isEnabled(), true);
  await page.setViewportSize({ width: 1365, height: 1050 });
  await page.getByRole('button', { name: 'Next page' }).click();
  await page.waitForFunction(() => document.querySelector('.projection-text')?.textContent?.startsWith('<img'));
  await page.screenshot({ path: path.join(output, 'projection-content-desktop.png'), fullPage: true });
  await page.evaluate(() => window.hitlPreview.setReviewEnabled(true));
  await page.getByText('Complete arguments could not be verified. Approval is unavailable', { exact: true }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Approve this call' }).isDisabled(), true);
  assert.equal(await page.getByRole('button', { name: 'Deny', exact: true }).isEnabled(), true);
  await page.evaluate(() => window.hitlPreview.setReviewFailure(false));
  await page.getByRole('button', { name: 'Reload content' }).click();
  await page.getByText('Argument items 1–100 / 109', { exact: true }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Approve this call' }).isEnabled(), true);
  assert.equal(await page.evaluate(() => window.injected), undefined);
  assert.equal(await page.locator('.approval-review-tree').getByText('{} (0)', { exact: true }).count(), 1);
  assert.ok(await page.getByText('Redacted (Credential)', { exact: true }).isVisible());
  assert.ok(await page.locator('.approval-review-tree').getByText('"/items/10"', { exact: true }).isVisible());
  await page.screenshot({ path: path.join(output, 'approval-review-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByRole('button', { name: 'Next page' }).click();
  await page.getByText('complete-item-104', { exact: true }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Next page' }).isDisabled(), true);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  await page.screenshot({ path: path.join(output, 'approval-review-mobile.png'), fullPage: true });
  await page.evaluate(() => window.hitlPreview.setAvailable(false));
  assert.equal(await page.getByRole('button', { name: 'Approve this call' }).isDisabled(), true);
  await page.evaluate(() => { window.hitlPreview.setAvailable(true); window.hitlPreview.setVisible(false); window.hitlPreview.setReviewFailure(true); });
  await page.getByRole('heading', { name: 'Tool approval' }).waitFor({ state: 'hidden' });
  await page.evaluate(() => window.hitlPreview.setVisible(true));
  await page.getByText('Complete arguments could not be verified. Approval is unavailable', { exact: true }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Approve this call' }).isDisabled(), true);
  await page.evaluate(() => {
    document.documentElement.dataset.theme = 'dark';
    window.hitlPreview.setState(window.hitlPreview.fixtures.approval);
    return window.hitlPreview.language('zh-CN');
  });
  await page.setViewportSize({ width: 1365, height: 1050 });
  await page.getByRole('heading', { name: '工具审批' }).waitFor();
  await page.screenshot({ path: path.join(output, 'human-interaction-approval-dark.png'), fullPage: true });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  await page.evaluate(() => {
    const state = structuredClone(window.hitlPreview.fixtures.approval);
    state.snapshot.approval.status = 'approved';
    state.snapshot.run.pause_status = 'active';
    window.hitlPreview.setState(state);
  });
  await page.locator('.hitl-completed').waitFor();
  assert.equal(await page.getByRole('button', { name: '批准此次调用', exact: true }).count(), 0);
  assert.equal(await page.locator('.hitl-pause').count(), 0);
  await page.locator('.hitl-completed > summary').click();
  assert.ok(await page.locator('.hitl-completed p').first().isVisible());
  assert.deepEqual(failures, []);
  console.log('HITL browser checks passed: answers and original retries, reference complete-tree failure/reload, empty containers/array order/redactions, remount revocation, unavailable controls, escaped content and desktop/mobile/dark layouts.');
  }
} finally {
  await browser?.close();
  if (server) await new Promise((resolve) => server.httpServer.close(resolve));
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  assert.ok(path.basename(temporary).startsWith('devflow-hitl-ui-'));
  await rm(temporary, { recursive: true, force: true });
}
