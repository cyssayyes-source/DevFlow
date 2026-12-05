import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const profile = await mkdtemp(path.join(tmpdir(), 'devflow-observe-installed-'));
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_RENDERER_URL;
const seed = (...args) => JSON.parse(execFileSync(path.join(desktop, '.backend-runtime/python/python.exe'), ['-I',
  path.join(desktop, 'tests/run-observation-seed.py'), path.join(desktop, '.backend-runtime/application'), path.join(profile, 'backend'), ...args],
{ encoding: 'utf8', windowsHide: true, timeout: 30_000 }));
let application;
async function launch() {
  application = await electron.launch({ executablePath: require('electron'), args: [desktop, `--user-data-dir=${profile}`], cwd: desktop, env });
  const page = await application.firstWindow();
  const deadline = Date.now() + 30_000;
  for (;;) {
    const status = await page.evaluate(() => window.devflowDesktop?.getBackendStatus());
    if (status?.phase === 'ready') { assert.ok(status.capabilities.includes('run.observe')); break; }
    assert.ok(Date.now() < deadline, `Readiness timeout: ${JSON.stringify(status)}`);
    await page.waitForTimeout(100);
  }
  return page;
}
async function observe(page, selection) {
  await page.evaluate((value) => {
    window.observations = [];
    window.stopObservation = window.devflowDesktop.observeRun(value, (event) => window.observations.push(event));
  }, selection);
}
async function close() {
  await application.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); });
  await application.close();
  application = undefined;
}
try {
  const selection = seed();
  let page = await launch();
  await observe(page, { ...selection, workspaceId: 'workspace_foreign' });
  await page.waitForFunction(() => window.observations.some((event) => event.kind === 'state' && event.state.connection === 'blocked'));
  const foreign = await page.evaluate(() => window.observations.at(-1).state);
  assert.equal(foreign.error, 'BACKEND_INVALID_RESPONSE');
  assert.equal(foreign.snapshot, null);
  await page.evaluate(() => window.stopObservation());
  await observe(page, selection);
  await page.waitForFunction(() => window.observations.some((event) => event.kind === 'state'
    && ['streaming', 'blocked'].includes(event.state.connection)), undefined, { timeout: 15_000 });
  const first = await page.evaluate(() => window.observations.at(-1).state);
  assert.equal(first.connection, 'streaming', JSON.stringify(first));
  assert.equal(first.snapshot.run.id, selection.runId);
  assert.equal(first.snapshot.run.status, 'queued');
  assert.equal(first.snapshot.messages.items[0].content, 'Observe persisted fixture');
  const appended = seed('append', selection.runId);
  await page.waitForFunction((text) => window.observations.some((event) => event.kind === 'state'
    && event.state.snapshot?.messages.items.some((message) => message.content === text)), appended.text);
  const latest = await page.evaluate(() => window.observations.at(-1).state);
  assert.ok(latest.snapshot.run.last_event_seq > first.snapshot.run.last_event_seq);
  assert.equal(latest.snapshot.run.status, 'queued');
  const controls = await page.evaluate((runId) => window.devflowDesktop.cancelRun({ runId, idempotencyKey: 'unavailable', body: {} }), selection.runId);
  assert.deepEqual(controls, { outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' });
  const batch = seed('append', selection.runId, '55');
  await page.waitForFunction((sequence) => window.observations.at(-1)?.state?.snapshot?.run.last_event_seq === sequence, batch.sequence);
  const nextPage = await page.evaluate(async () => {
    const run = window.observations.at(-1).state.snapshot.run;
    const request = { runId: run.id, version: run.version, sequence: run.last_event_seq, collection: 'messages', direction: 'next', page: 0 };
    const result = await window.devflowDesktop.readRunPage(request);
    const repeated = await window.devflowDesktop.readRunPage(request);
    const injected = await window.devflowDesktop.readRunPage({ ...request, cursor: 'foreign' });
    return { result, repeated, injected };
  });
  assert.equal(nextPage.result.ok, true, JSON.stringify(nextPage));
  assert.equal(nextPage.result.value.page, 1);
  assert.equal(nextPage.result.value.hasMore, false);
  assert.ok(nextPage.result.value.items.some((message) => message.content === batch.last_text));
  assert.equal(nextPage.repeated.code, 'RUN_PAGE_CHANGED');
  assert.equal(nextPage.injected.code, 'RUN_PAGE_INVALID');
  await page.reload();
  await page.waitForFunction(() => Boolean(window.devflowDesktop?.observeRun));
  await observe(page, selection);
  await page.waitForFunction((text) => window.observations.some((event) => event.kind === 'state'
    && event.state.snapshot?.messages.items.some((message) => message.content === text)), appended.text);
  await close();
  page = await launch();
  await observe(page, selection);
  await page.waitForFunction(() => window.observations.some((event) => event.kind === 'state'
    && event.state.snapshot?.run.status === 'cancelled' && event.state.connection === 'idle'));
  const terminal = await page.evaluate(() => window.observations.at(-1).state.snapshot);
  assert.ok(terminal.run.result_message_id);
  assert.ok(!terminal.messages.items.some((message) => message.id === terminal.run.result_message_id));
  const resultPage = await page.evaluate((run) => window.devflowDesktop.readRunPage({ runId: run.id, version: run.version,
    sequence: run.last_event_seq, collection: 'messages', direction: 'next', page: 0 }), terminal.run);
  assert.equal(resultPage.ok, true, JSON.stringify(resultPage));
  assert.ok(resultPage.value.items.some((message) => message.id === terminal.run.result_message_id && message.usage_class === 'run_result'));
  await page.evaluate(() => window.stopObservation());
  await observe(page, { ...selection, runId: 'run_missing' });
  await page.waitForFunction(() => window.observations.some((event) => event.kind === 'state' && event.state.connection === 'blocked'));
  assert.equal(await page.evaluate(() => window.observations.at(-1).state.error), 'BACKEND_HTTP_404');
  await close();
  console.log('Installed Electron Run observation passed: real creation fixture, snapshot/SSE durable refresh, Unicode messages, bound message pagination, reload, lifecycle cancellation, restart terminal result beyond first page, missing Run and closed command capability.');
} finally {
  if (application) await close();
  assert.equal(path.dirname(profile), path.resolve(tmpdir()));
  assert.ok(path.basename(profile).startsWith('devflow-observe-installed-'));
  await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
