import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { createServer } from 'vite';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';

const require = createRequire(import.meta.url);
const desktop = fileURLToPath(new URL('../', import.meta.url));
const root = path.resolve(desktop, '..');
const cancelled = process.argv.includes('--cancelled');
const failed = process.argv.includes('--failed');
assert.ok(!(cancelled && failed), 'Select only one terminal scenario');
const producer = failed ? 'run-failure-producer.py' : cancelled ? 'run-cancellation-producer.py' : 'run-finalization-producer.py';
const terminal = failed ? 'Failed' : cancelled ? 'Cancelled' : 'Succeeded';
const intermediate = failed ? 'Recovering' : 'Cancelling';
const body = failed ? 'Run failed: CONTEXT_LIMIT_EXCEEDED. Mandatory context exceeds the fixed capacity. Execution has stopped; recorded work and usage are retained.'
  : cancelled ? 'Run cancelled. Execution has stopped; recorded work and usage are retained.' : '[redacted] complete';
const screenshotPrefix = failed ? 'run-failure' : cancelled ? 'run-cancellation' : 'run-finalization';
const facts = JSON.parse(execFileSync(path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python'),
  [path.join(desktop, 'tests', producer)], { cwd: root, encoding: 'utf8', timeout: 180_000,
    env: { ...process.env, PYTHONPATH: `${path.join(root, 'backend/src')}${path.delimiter}${root}`, PYTHONUTF8: '1' }, maxBuffer: 16 * 1024 * 1024 }));
const codec = new FrozenV2BackendContractCodec();
for (const phase of ['before', 'rolled_back', 'after', 'reopened']) codec.validateResponse('getRun', 200, facts[phase]);
if (facts.accepted) codec.validateResponse('getRun', 200, facts.accepted);
const server = await createServer({ root: desktop, optimizeDeps: { noDiscovery: true,
  include: ['react', 'react/jsx-dev-runtime', 'react-dom/client', 'react-i18next', 'i18next', 'lucide-react'] },
  server: { host: '127.0.0.1', port: 0, strictPort: false },
  plugins: [{ name: 'run-finalization-facts', configureServer(instance) {
    instance.middlewares.use('/__run-finalization', (_request, response) => {
      response.setHeader('Content-Type', 'application/json'); response.setHeader('Cache-Control', 'no-store');
      response.end(JSON.stringify(facts));
    });
  } }] });
let browser;
try {
  await server.listen();
  const address = server.httpServer.address();
  if (process.argv.includes('--serve')) {
    console.log(`Formal result preview: http://127.0.0.1:${address.port}/tests/ui/run-finalization.html`);
    await new Promise((resolve) => { process.once('SIGINT', resolve); process.once('SIGTERM', resolve); });
  } else {
    const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
    browser = await chromium.launch({ headless: true, ...(process.env.DEVFLOW_BROWSER_CHANNEL ? { channel: process.env.DEVFLOW_BROWSER_CHANNEL } : {}) });
    const page = await browser.newPage({ viewport: { width: 1365, height: 1050 } });
    page.setDefaultTimeout(15_000); page.setDefaultNavigationTimeout(20_000);
    const failures = []; page.on('pageerror', (error) => { failures.push(error.message); console.error(error.message); });
    await page.goto(`http://127.0.0.1:${address.port}/tests/ui/run-finalization.html`);
    await page.getByText('Active', { exact: true }).waitFor();
    await page.getByText('No formal result yet', { exact: true }).waitFor();
    await page.getByText('Validation not run', { exact: true }).waitFor();
    if (facts.accepted) {
      await page.evaluate(() => window.finalizationPreview.show('accepted'));
      await page.getByText(intermediate, { exact: true }).waitFor();
      await page.getByText('No formal result yet', { exact: true }).waitFor();
    }
    await page.evaluate(() => window.finalizationPreview.show('rolled_back'));
    await page.getByText(facts.accepted ? intermediate : 'Active', { exact: true }).waitFor();
    await page.getByText('No formal result yet', { exact: true }).waitFor();
    await page.evaluate(() => window.finalizationPreview.show('after'));
    await page.getByText(terminal, { exact: true }).waitFor();
    await page.getByText('Validation not run', { exact: true }).waitFor();
    await page.getByText('View content', { exact: true }).click();
    await page.getByText(body, { exact: true }).waitFor();
    const reads = await page.evaluate(() => window.finalizationPreview.reads);
    assert.ok(reads.length >= 1 && reads.length <= 2);
    const result = facts.after.messages.items.find((message) => message.id === facts.after.run.result_message_id);
    assert.ok(reads.every((request) => request.run_id === result.run_id && request.artifact_id === result.content_ref
      && request.sha256 === result.content_hash && request.offset === 0));
    assert.equal((await page.locator('body').innerText()).includes('Explanation complete'), false);
    await page.getByRole('tab', { name: 'Messages', exact: true }).click();
    const formal = page.getByRole('article', { name: 'Formal result', exact: true });
    // Changing tabs mounts a new lazy body reader; it still opens the same
    // formal Message reference rather than rendering the original raw report.
    await formal.getByText('View content', { exact: true }).click();
    await formal.getByText(body, { exact: true }).waitFor();
    assert.equal(await formal.count(), 1);
    if (facts.accepted) {
      await page.getByRole('tab', { name: 'Input history', exact: true }).click();
      await page.getByText('Unapplied requirement', { exact: true }).waitFor();
      await page.getByText('Not applied', { exact: true }).waitFor();
      await page.getByText(failed ? 'RUN_FAILED' : 'RUN_CANCELLED', { exact: true }).waitFor();
    }
    await page.getByRole('tab', { name: 'Overview', exact: true }).click();
    await page.getByText('View content', { exact: true }).click();
    await page.getByText(body, { exact: true }).waitFor();
    const output = path.resolve(root, 'output/playwright'); await mkdir(output, { recursive: true });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.screenshot({ path: path.join(output, `${screenshotPrefix}-desktop.png`), fullPage: true });
    await page.setViewportSize({ width: 375, height: 812 });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.screenshot({ path: path.join(output, `${screenshotPrefix}-mobile.png`), fullPage: true });
    await page.evaluate(() => window.finalizationPreview.setMounted(false));
    await page.getByRole('heading', { name: 'Task records', exact: true }).waitFor({ state: 'hidden' });
    await page.evaluate(() => { window.finalizationPreview.show('reopened'); window.finalizationPreview.setMounted(true); });
    await page.getByText(terminal, { exact: true }).waitFor();
    await page.getByText('View content', { exact: true }).click();
    await page.getByText(body, { exact: true }).waitFor();
    await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; return window.finalizationPreview.language('zh-CN'); });
    await page.getByText(failed ? '失败' : cancelled ? '已取消' : '已成功', { exact: true }).waitFor();
    await page.getByText('未执行验证', { exact: true }).waitFor();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.screenshot({ path: path.join(output, `${screenshotPrefix}-dark-mobile.png`), fullPage: true });
    assert.deepEqual(failures, []);
    console.log(`${terminal} result browser passed: actual nonterminal/rollback/committed facts, not_run validation, K6 redaction, tab/remount/reopen and desktop/mobile/dark layouts.`);
  }
} finally { await browser?.close(); await server.close(); }
