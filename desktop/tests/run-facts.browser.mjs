import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { createServer } from 'vite';
import { codec, questionState } from './human-interaction-fixtures.mjs';
import { LogicalObservationCodec } from '../dist/electron/main/backend/logicalObservationCodec.js';
import { fixtures as logicalFixtures } from './logical-observation-fixtures.mjs';

const require = createRequire(import.meta.url);
const desktop = fileURLToPath(new URL('../', import.meta.url));
const output = path.resolve(desktop, '../output/playwright');
const active = questionState();
const content = '<img src=x onerror="window.injected=true">\nPersisted process record \u{1f600}\u4e2d';
Object.assign(active.snapshot.messages.items[0], { content, content_offset: [...content].length });
Object.assign(active.snapshot.budget, { measurement_quality: 'unknown' });
active.snapshot.budget.reserved.tokens = 4096;
active.snapshot.tools = [{ call_id: 'call_test', tool_name: 'process', tool_version: 1, status: 'succeeded',
  context_revision: 0, based_input_seq: 0, summary: 'Exit observed. Validation applicability is separate.' }];
active.snapshot.changes = [{ change_set_id: 'changes_test', call_id: 'call_patch', status: 'partial', file_count: 2 }];
active.snapshot.validation_records = [{ id: 'validation_test', run_id: active.selection.runId, call_id: 'call_test',
  observed_result: 'passed', scope_hash: 'a'.repeat(64), environment_hash: 'b'.repeat(64), recorded_at: '2026-12-05T00:00:00Z' }];
active.snapshot.next_tools_cursor = 'more_tools';
const terminal = structuredClone(active);
Object.assign(terminal.snapshot.run, { status: 'cancelled', blocking_question_id: null, validation_status: 'inconclusive',
  finished_at: '2026-12-05T00:01:00Z', result_message_id: 'result_test' });
terminal.snapshot.question = null;
terminal.snapshot.messages.items.push({ ...terminal.snapshot.messages.items[0], id: 'result_test', usage_class: 'run_result',
  status: 'final', content: 'Cancelled with existing changes retained.', content_offset: 41 });
terminal.snapshot.messages.items[1].content_offset = [...terminal.snapshot.messages.items[1].content].length;
terminal.connection = 'idle';
const outsidePage = structuredClone(terminal);
outsidePage.snapshot.messages.items.pop();
outsidePage.snapshot.messages.next_cursor = 'message_demo';
const reference = structuredClone(active);
const referenceText = 'a'.repeat(16_383) + '\u{1f600}' + content;
Object.assign(reference.snapshot.messages.items[0], { content_ref: 'projection_message',
  content_hash: createHash('sha256').update(referenceText).digest('hex'), content_offset: [...referenceText].length, status: 'final' });
delete reference.snapshot.messages.items[0].content;
const inputHistory = structuredClone(active);
Object.assign(inputHistory.snapshot.run, { received_input_seq: 3, applied_input_seq: 1 });
inputHistory.snapshot.question.based_input_seq = 1;
const inputBase = { run_id: active.selection.runId, received_at: '2026-12-05T00:00:00Z', payload_hash: 'a'.repeat(64) };
inputHistory.snapshot.inputs = { received_input_seq: 3, applied_input_seq: 1, context_revision: 0, next_after_input_seq: 2,
  items: [{ ...inputBase, id: 'input_one', input_seq: 1, kind: 'guidance', message_id: 'message_input_one', status: 'applied', text: content },
    { ...inputBase, id: 'input_two', input_seq: 2, kind: 'answer', message_id: 'message_input_two', status: 'not_applied',
      question_id: 'question_prior', question_revision: 1, disposition: 'skipped', not_applied_reason: 'Cancelled before graph consumption.' }] };
const fixtures = { active, terminal, outsidePage, reference, inputHistory };
for (const state of Object.values(fixtures)) codec.validateResponse('getRun', 200, state.snapshot);
const logical = structuredClone(active);
delete logical.snapshot.budget;
Object.assign(logical.snapshot, { contract_version: 'logical-observation.v1',
  accounting: { ...structuredClone(logicalFixtures.snapshot.accounting), run_id: logical.selection.runId } });
new LogicalObservationCodec().validateResponse('getRun', 200, logical.snapshot);
fixtures.logical = logical;
fixtures.referenceText = referenceText;
fixtures.lastTools = [{ ...active.snapshot.tools[0], call_id: 'last_call', tool_name: 'last_tool' }];
fixtures.lastInputs = [{ ...inputBase, id: 'input_three', input_seq: 3, kind: 'answer', message_id: 'message_input_three', status: 'received',
  question_id: 'question_current', question_revision: 2, disposition: 'submitted', values: { confirmed: false, retries: 0, notes: '', suites: [] } }];
codec.validateResponse('getRun', 200, { ...inputHistory.snapshot, inputs: { ...inputHistory.snapshot.inputs, items: fixtures.lastInputs, next_after_input_seq: null } });
codec.validateResponse('getRun', 200, { ...active.snapshot, tools: fixtures.lastTools, next_tools_cursor: null });
const server = await createServer({ root: desktop,
  optimizeDeps: { noDiscovery: true, include: ['react', 'react-dom/client', 'react-i18next', 'i18next', 'lucide-react'] },
  server: { host: '127.0.0.1', port: 0, strictPort: false, watch: null },
  plugins: [{ name: 'run-facts-fixtures', configureServer(instance) {
    instance.middlewares.use('/__run-facts', (_request, response) => {
      response.setHeader('Content-Type', 'application/json'); response.setHeader('Cache-Control', 'no-store');
      response.end(JSON.stringify(fixtures));
    });
  } }] });
let browser;
try {
  await server.listen();
  const address = server.httpServer.address();
  if (process.argv.includes('--serve')) {
    console.log(`Task records preview: http://127.0.0.1:${address.port}/tests/ui/run-facts.html`);
    await new Promise((resolve) => { process.once('SIGINT', resolve); process.once('SIGTERM', resolve); });
  } else {
    const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
    browser = await chromium.launch({ headless: true, ...(process.env.DEVFLOW_BROWSER_CHANNEL ? { channel: process.env.DEVFLOW_BROWSER_CHANNEL } : {}) });
    const page = await browser.newPage({ viewport: { width: 1365, height: 1000 } });
    page.setDefaultTimeout(15_000);
    page.setDefaultNavigationTimeout(20_000);
    const failures = [];
    page.on('pageerror', (error) => { failures.push(error.message); console.error(error.message); });
    await page.goto(`http://127.0.0.1:${address.port}/tests/ui/run-facts.html`);
    await page.getByRole('heading', { name: 'Messages', exact: true }).waitFor();
    assert.equal(await page.locator('.run-facts-conversation .run-fact-message pre').count(), 0, 'Internal process messages are not formal conversation replies');
    assert.equal(await page.getByRole('tab', { name: 'Overview' }).isVisible(), false);
    assert.equal(await page.locator('.run-facts-identity').isVisible(), false);
    await mkdir(output, { recursive: true });
    await page.screenshot({ path: path.join(output, 'run-conversation-desktop.png'), fullPage: true });
    await page.setViewportSize({ width: 375, height: 812 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.screenshot({ path: path.join(output, 'run-conversation-mobile.png'), fullPage: true });
    await page.setViewportSize({ width: 1365, height: 1000 });
    await page.locator('.run-facts-diagnostics > summary').click();
    assert.equal(await page.getByRole('tab', { name: 'Messages' }).getAttribute('aria-selected'), 'true');
    await page.getByRole('tab', { name: 'Overview' }).click();
    await page.getByText('Validation not run', { exact: true }).waitFor();
    await page.getByText('Measurement quality: Unknown', { exact: true }).waitFor();
    assert.equal(await page.getByRole('row').filter({ hasText: 'Token' }).innerText(), 'Token\t120\t4,096\t32,000');
    const checkBudgetLimits = async (locale, labels) => {
      const format = new Intl.NumberFormat(locale);
      const limits = active.snapshot.budget.limits;
      const terms = page.locator('.run-fact-details dt');
      for (const [key, label] of labels) {
        const term = terms.getByText(label, { exact: true });
        await term.waitFor();
        assert.equal(await term.evaluate((element) => element.nextElementSibling?.textContent), format.format(limits[key]));
      }
      await page.locator(`time[datetime="${active.snapshot.budget.deadline_at}"]`).waitFor();
    };
    await checkBudgetLimits('en', [
      ['max_attempts_per_step', 'Maximum attempts per step'],
      ['max_output_tokens_per_attempt', 'Maximum output tokens per attempt'],
      ['deadline_seconds', 'Deadline duration (seconds)'],
    ]);
    await page.getByText('No formal result yet', { exact: true }).waitFor();
    await mkdir(output, { recursive: true });
    await page.screenshot({ path: path.join(output, 'run-facts-desktop.png'), fullPage: true });
    await page.getByRole('tab', { name: 'Overview' }).focus();
    await page.keyboard.press('ArrowRight');
    assert.equal(await page.getByRole('tab', { name: 'Messages' }).getAttribute('aria-selected'), 'true');
    assert.equal(await page.locator('.run-fact-message pre').innerText(), content);
    assert.equal(await page.evaluate(() => window.injected), undefined);
    await page.getByText('Message source', { exact: true }).click();
    await page.getByText('attempt_demo', { exact: true }).waitFor();
    await page.getByRole('tab', { name: 'Tool calls' }).click();
    await page.getByText('Succeeded', { exact: true }).waitFor();
    await page.getByText('More records exist beyond this snapshot page', { exact: true }).waitFor();
    await page.getByRole('button', { name: 'Next page' }).click();
    await page.getByText('last_tool v1', { exact: true }).waitFor();
    assert.equal(await page.getByRole('button', { name: 'Next page' }).isDisabled(), true);
    assert.deepEqual(await page.evaluate(() => window.runFactsPreview.requests.map((request) => [request.direction, request.page])), [['first', 0], ['next', 0]]);
    await page.getByRole('button', { name: 'Back to first page' }).click();
    await page.getByText('process v1', { exact: true }).waitFor();
    await page.evaluate(() => window.runFactsPreview.setState(window.runFactsPreview.fixtures.inputHistory));
    await page.getByRole('tab', { name: 'Input history' }).click();
    await page.getByText('Applied / received inputs: 1 / 3', { exact: true }).waitFor();
    await page.getByText('Cancelled before graph consumption.', { exact: true }).waitFor();
    await page.getByText('Skipped', { exact: true }).waitFor();
    assert.equal(await page.evaluate(() => window.injected), undefined);
    await page.screenshot({ path: path.join(output, 'run-inputs-desktop.png'), fullPage: true });
    await page.getByRole('button', { name: 'Next page' }).click();
    await page.getByText('#3 Answer question', { exact: true }).waitFor();
    assert.match(await page.locator('.run-fact-message pre').innerText(), /"confirmed": false/);
    assert.match(await page.locator('.run-fact-message pre').innerText(), /"retries": 0/);
    await page.getByText('Input source', { exact: true }).click();
    await page.getByText('question_current', { exact: true }).waitFor();
    await page.setViewportSize({ width: 375, height: 812 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.screenshot({ path: path.join(output, 'run-inputs-mobile.png'), fullPage: true });
    assert.equal(await page.getByRole('button', { name: 'Next page' }).isDisabled(), true);
    await page.evaluate(() => window.runFactsPreview.setState(window.runFactsPreview.fixtures.active));
    await page.setViewportSize({ width: 1365, height: 1000 });
    await page.getByRole('tab', { name: 'Changes' }).click();
    await page.getByText('Partial', { exact: true }).waitFor();
    await page.getByText('Files: 2', { exact: true }).waitFor();
    await page.getByRole('tab', { name: 'Validation records' }).click();
    await page.getByText('Historical validation status: Validation not run', { exact: true }).waitFor();
    await page.getByText('Validation passed', { exact: true }).waitFor();
    await page.setViewportSize({ width: 375, height: 812 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.screenshot({ path: path.join(output, 'run-facts-validation-mobile.png'), fullPage: true });
    await page.evaluate(() => window.runFactsPreview.setState(window.runFactsPreview.fixtures.terminal));
    await page.getByRole('tab', { name: 'Overview' }).click();
    await page.locator('.run-facts-conversation').getByText('Cancelled with existing changes retained.', { exact: true }).waitFor();
    await page.locator('.run-facts-body').getByText('Cancelled with existing changes retained.', { exact: true }).waitFor();
    await page.getByText('Validation inconclusive', { exact: true }).waitFor();
    await page.evaluate(() => window.runFactsPreview.setState(window.runFactsPreview.fixtures.outsidePage));
    await page.getByText('The formal result is not loaded on the current message page', { exact: true }).waitFor();
    await page.evaluate(() => window.runFactsPreview.setState(window.runFactsPreview.fixtures.reference));
    await page.getByRole('tab', { name: 'Messages' }).click();
    await page.getByText('View content', { exact: true }).waitFor();
    assert.equal(await page.evaluate(() => window.runFactsPreview.projectionRequests.length), 0);
    await page.getByText('View content', { exact: true }).click();
    const projection = page.getByRole('region', { name: 'Projection content' });
    await projection.getByText(`Characters 1–16384 / ${[...referenceText].length}`, { exact: true }).waitFor();
    assert.equal(await projection.locator('pre').innerText(), [...referenceText].slice(0, 16384).join(''));
    await projection.getByRole('button', { name: 'Next page', exact: true }).click();
    await projection.getByText(`Characters 16385–${[...referenceText].length} / ${[...referenceText].length}`, { exact: true }).waitFor();
    assert.equal(await projection.locator('pre').innerText(), content);
    assert.equal(await page.evaluate(() => window.injected), undefined);
    assert.equal(await projection.getByRole('button', { name: 'Next page', exact: true }).isDisabled(), true);
    await page.screenshot({ path: path.join(output, 'run-message-content-mobile.png'), fullPage: true });
    await projection.getByRole('button', { name: 'Previous page', exact: true }).click();
    await projection.getByText(`Characters 1–16384 / ${[...referenceText].length}`, { exact: true }).waitFor();
    await page.evaluate(() => { window.runFactsPreview.failProjection = true; });
    await projection.getByRole('button', { name: 'Reload content', exact: true }).click();
    await projection.getByText('Content could not be read', { exact: true }).waitFor();
    assert.equal(await projection.locator('pre').innerText(), '');
    await page.evaluate(() => { window.runFactsPreview.failProjection = false; });
    await projection.getByRole('button', { name: 'Reload content', exact: true }).click();
    await projection.getByText(`Characters 1–16384 / ${[...referenceText].length}`, { exact: true }).waitFor();
    await page.getByText('View content', { exact: true }).click();
    assert.equal(await projection.count(), 0);
    await page.getByText('View content', { exact: true }).click();
    await projection.getByText(`Characters 1–16384 / ${[...referenceText].length}`, { exact: true }).waitFor();
    await page.setViewportSize({ width: 1365, height: 1000 });
    await page.screenshot({ path: path.join(output, 'run-message-content-desktop.png'), fullPage: true });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.setViewportSize({ width: 375, height: 812 });
    await page.evaluate(() => {
      const state = structuredClone(window.runFactsPreview.fixtures.active);
      state.stale = true; state.connection = 'blocked';
      window.runFactsPreview.setState(state);
      document.documentElement.dataset.theme = 'dark';
      return window.runFactsPreview.language('zh-CN');
    });
    await page.getByText('连接未同步，显示上次确认的记录', { exact: true }).waitFor();
    await page.getByRole('tab', { name: '概览' }).click();
    await checkBudgetLimits('zh-CN', [
      ['max_attempts_per_step', '\u6bcf\u6b65\u9aa4\u8bf7\u6c42\u4e0a\u9650'],
      ['max_output_tokens_per_attempt', '\u5355\u6b21\u8f93\u51fa Token \u4e0a\u9650'],
      ['deadline_seconds', '\u622a\u6b62\u65f6\u957f\uff08\u79d2\uff09'],
    ]);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.screenshot({ path: path.join(output, 'run-facts-dark-mobile.png'), fullPage: true });
    await page.evaluate(() => {
      window.runFactsPreview.setState(window.runFactsPreview.fixtures.logical);
      document.documentElement.dataset.theme = 'light';
      return window.runFactsPreview.language('en');
    });
    await page.getByRole('heading', { name: 'Execution usage', exact: true }).waitFor();
    const assertUsage = async (locale, label) => {
      const format = new Intl.NumberFormat(locale), accounting = logical.snapshot.accounting;
      const loops = page.locator('.run-fact-details dt').getByText(label, { exact: true });
      assert.equal(await loops.evaluate((element) => element.nextElementSibling?.textContent),
        `${format.format(accounting.consumed.logical_steps)} / ${format.format(accounting.limits.max_loops)}`);
      assert.equal(await page.getByRole('row').filter({ hasText: 'Token' }).innerText(),
        `Token\t${format.format(accounting.consumed.tokens)}\t${format.format(accounting.reserved.tokens)}`);
      assert.equal(await page.locator('table thead th').count(), 3);
      assert.equal(await page.locator('.run-facts-body time').count(), 0);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    };
    assert.equal(await page.getByRole('heading', { name: 'Budget', exact: true }).count(), 0);
    await assertUsage('en', 'Reasoning loops used / limit');
    await page.screenshot({ path: path.join(output, 'run-logical-usage-mobile.png'), fullPage: true });
    await page.setViewportSize({ width: 1365, height: 1000 });
    await assertUsage('en', 'Reasoning loops used / limit');
    await page.screenshot({ path: path.join(output, 'run-logical-usage-desktop.png'), fullPage: true });
    await page.setViewportSize({ width: 375, height: 812 });
    await page.evaluate(() => {
      document.documentElement.dataset.theme = 'dark';
      return window.runFactsPreview.language('zh-CN');
    });
    await page.getByRole('heading', { name: '\u6267\u884c\u7528\u91cf', exact: true }).waitFor();
    await assertUsage('zh-CN', '\u5df2\u7528\u63a8\u7406\u8f6e\u6b21 / \u4e0a\u9650');
    await page.screenshot({ path: path.join(output, 'run-logical-usage-dark-mobile.png'), fullPage: true });
    await page.evaluate(() => window.runFactsPreview.setState(null));
    await page.getByText('等待任务快照', { exact: true }).waitFor();
    assert.deepEqual(failures, []);
    console.log('Run facts browser checks passed: logical accounting without budget/deadline, legacy budget regression, original facts/paging, references, stale states, keyboard tabs, escaped Unicode, English/Chinese and desktop/mobile/dark.');
  }
} finally { await browser?.close(); await server.close(); }
