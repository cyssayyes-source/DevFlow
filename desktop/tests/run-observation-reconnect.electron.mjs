import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { cp, mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { fixtures, snapshot, selection } from './logical-observation-fixtures.mjs';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';
import { LogicalObservationCodec } from '../dist/electron/main/backend/logicalObservationCodec.js';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = fileURLToPath(new URL('../', import.meta.url));
const compiled = path.join(desktop, 'dist/electron');
const repository = path.resolve(desktop, '..');
const fixtureRoot = path.join(repository, '.local', 'test-fixtures');
await mkdir(fixtureRoot, { recursive: true });
const directory = await mkdtemp(path.join(fixtureRoot, 'devflow-observation-reconnect-'));
const output = path.resolve(desktop, '../output/playwright');
const token = randomBytes(32).toString('hex'), requests = [], failures = [], streams = new Set();
const logical = snapshot(), legacy = structuredClone(fixtures.http.getRun.response);
const legacyId = 'run_legacy';
legacy.run.id = legacyId;
for (const value of [legacy.question, ...legacy.messages.items, ...legacy.inputs.items, ...legacy.tools,
  ...legacy.changes, ...legacy.validation_records]) if (value?.run_id) value.run_id = legacyId;
new FrozenV2BackendContractCodec().validateResponse('getRun', 200, legacy);
new LogicalObservationCodec().validateResponse('getRun', 200, logical);
const originalLogicalId = logical.run.id;
let mode = 'healthy', held, application, page, other, passed = false;
const started = performance.now();
const error = (code) => ({ request_id: 'offline_observation', error: { code, message: 'Offline observation fixture', retryable: false, details: {} } });
for (const [status, code] of [[409, 'RUN_OBSERVATION_PROTOCOL_MISMATCH'], [503, 'TEMPORARY_UNAVAILABLE']])
  new LogicalObservationCodec().validateResponse('getRun', status, error(code));
const json = (response, status, value) => { response.writeHead(status, { 'Content-Type': 'application/json' }); response.end(JSON.stringify(value)); };
const server = createServer((request, response) => {
  try {
    assert.equal(request.headers.authorization, `Bearer ${token}`);
    assert.equal(request.method, 'GET');
    const url = new URL(request.url, 'http://127.0.0.1');
    requests.push({ method: request.method, pathname: url.pathname, query: url.search, mode });
    const match = /^\/(logical-observation\/v1|api\/v2)\/runs\/([A-Za-z0-9_-]+)(\/events)?$/.exec(url.pathname);
    assert.ok(match, `Unexpected route ${url.pathname}`);
    const [, domain, id, events] = match;
    assert.ok([originalLogicalId, legacyId].includes(id));
    if (domain === 'logical-observation/v1' && id === legacyId) return json(response, 409, error('RUN_OBSERVATION_PROTOCOL_MISMATCH'));
    assert.equal(domain, id === legacyId ? 'api/v2' : 'logical-observation/v1');
    const value = id === legacyId ? legacy : logical;
    if (events) {
      assert.equal(url.searchParams.get('after_seq'), String(value.run.last_event_seq));
      response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' });
      response.write(': connected\n\n'); streams.add(response);
      response.on('close', () => streams.delete(response));
    } else if (mode === 'unavailable') json(response, 503, error('TEMPORARY_UNAVAILABLE'));
    else if (mode === 'invalid') json(response, 200, { ...value, unrecognized: true });
    else if (mode === 'hold') { assert.equal(held, undefined); held = () => json(response, 200, value); }
    else json(response, 200, value);
  } catch (failure) { failures.push(failure.message); response.destroy(); }
});
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(read, predicate, label, timeout = 25_000) {
  const deadline = performance.now() + timeout;
  let value;
  do { value = await read(); if (predicate(value)) return value; await wait(50); } while (performance.now() < deadline);
  assert.fail(`${label}: ${JSON.stringify(value)}`);
}
const facts = () => application.evaluate(() => structuredClone(globalThis.observationFixture));
const current = () => page.evaluate(() => window.observationProbe?.at(-1));
const retry = (value, target = page) => target.evaluate((value) => window.devflowDesktop.retryRunObservation(value), value);
async function observe(value) {
  await page.evaluate((value) => {
    window.observationStop?.(); window.observationProbe = [];
    window.observationStop = window.devflowDesktop.observeRun(value, (update) => window.observationProbe.push(update));
  }, value);
  return until(current, (value) => value?.kind === 'state' && value.state.connection === 'streaming', 'Streaming original selection');
}
async function exhaust() {
  mode = 'unavailable';
  for (const stream of streams) stream.end();
  const blocked = await until(current, (value) => value?.state?.connection === 'blocked', 'Exhausted original retry policy');
  assert.equal(blocked.state.stale, true); assert.equal(blocked.state.error, 'BACKEND_HTTP_503');
  const count = requests.length; await wait(150); assert.equal(requests.length, count);
  return blocked;
}
async function stopObservation() {
  await page.evaluate(async () => { window.observationStop?.(); await window.devflowDesktop.getBackendStatus(); });
  await until(() => streams.size, (size) => size === 0, 'Original SSE closed');
}
try {
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const binding = { host: '127.0.0.1', port: server.address().port, token };
  await writeFile(path.join(directory, 'package.json'), JSON.stringify({ name: 'devflow-observation-test', type: 'module', main: 'entry.mjs' }));
  await writeFile(path.join(directory, 'entry.mjs'), `import { install } from ${JSON.stringify(pathToFileURL(path.join(desktop, 'tests/fixtures/observation-reconnect-main.mjs')).href)};\nawait install(${JSON.stringify({ compiled, binding })});\n`);
  const env = { ...process.env }; delete env.ELECTRON_RUN_AS_NODE; delete env.DEVFLOW_RENDERER_URL;
  application = await electron.launch({ executablePath: require('electron'), args: [directory, `--user-data-dir=${path.join(directory, 'profile')}`],
    cwd: directory, env, timeout: 30_000 });
  page = await application.firstWindow();
  await until(() => page.evaluate(() => window.devflowDesktop?.getBackendStatus()), (state) => state?.phase === 'ready', 'Fixture lifecycle ready');
  const security = await application.evaluate(({ BrowserWindow }) => {
    const settings = BrowserWindow.getAllWindows()[0].webContents.getLastWebPreferences();
    return { sandbox: settings.sandbox, contextIsolation: settings.contextIsolation, nodeIntegration: settings.nodeIntegration };
  });
  assert.deepEqual(security, { sandbox: true, contextIsolation: true, nodeIntegration: false });
  const selected = selection(logical);
  const first = await observe(selected);
  assert.equal(first.state.snapshot.accounting.limits_ref, logical.accounting.limits_ref);
  assert.equal(await page.evaluate(() => typeof window.require), 'undefined');
  const blocked = await exhaust();
  assert.deepEqual(blocked.state.snapshot, first.state.snapshot);
  assert.equal(requests.filter((request) => request.mode === 'unavailable').length, 5);
  const before = requests.length;
  assert.deepEqual(await retry({ ...selected, workspaceId: 'foreign' }), { ok: false, code: 'RUN_SELECTION_CONFLICT' });
  assert.deepEqual(await retry({ ...selected, url: 'https://example.invalid' }), { ok: false, code: 'INVALID_OBSERVATION' });
  await application.evaluate(() => { globalThis.observationFixture.state.phase = 'reconciling'; });
  assert.deepEqual(await retry(selected), { ok: false, code: 'BACKEND_UNAVAILABLE' });
  await application.evaluate(() => { globalThis.observationFixture.state.phase = 'ready'; globalThis.observationFixture.transportAvailable = false; });
  assert.deepEqual(await retry(selected), { ok: false, code: 'BACKEND_UNAVAILABLE' });
  await application.evaluate(() => { globalThis.observationFixture.transportAvailable = true; });
  await application.evaluate(async ({ BrowserWindow }, preload) => {
    const foreign = new BrowserWindow({ show: false, webPreferences: { preload, sandbox: true, contextIsolation: true, nodeIntegration: false } });
    await foreign.loadURL('devflow://app/');
  }, path.join(compiled, 'preload/index.cjs'));
  other = application.windows().find((window) => window !== page);
  await other.waitForFunction(() => typeof window.devflowDesktop?.retryRunObservation === 'function');
  assert.deepEqual(await retry(selected, other), { ok: false, code: 'INVALID_OBSERVATION' });
  await other.close(); other = undefined;
  assert.equal(requests.length, before);
  mode = 'hold';
  const concurrent = await page.evaluate((value) => Promise.all([
    window.devflowDesktop.retryRunObservation(value), window.devflowDesktop.retryRunObservation(value),
  ]), selected);
  assert.deepEqual(concurrent, [{ ok: true }, { ok: false, code: 'OBSERVATION_RETRY_UNAVAILABLE' }]);
  await until(() => Boolean(held), Boolean, 'One held snapshot read');
  const refreshing = await until(current, (value) => value.state.connection === 'refreshing', 'Retained stale snapshot');
  assert.equal(refreshing.state.stale, true); assert.deepEqual(refreshing.state.snapshot, first.state.snapshot);
  assert.equal(requests.length, before + 1);
  mode = 'healthy'; held(); held = undefined;
  const resumed = await until(current, (value) => value?.state?.connection === 'streaming', 'Reconnected original stream');
  assert.equal(resumed.state.stale, false); assert.deepEqual(resumed.state.snapshot, first.state.snapshot);
  assert.deepEqual((await facts()).retryStores, [1]); assert.equal((await facts()).stores.length, 1);
  mode = 'invalid'; for (const stream of streams) stream.end();
  await until(current, (value) => value?.state?.connection === 'blocked' && value.state.error === 'BACKEND_INVALID_RESPONSE', 'Invalid protocol refused');
  const invalidCount = requests.length;
  assert.deepEqual(await retry(selected), { ok: false, code: 'OBSERVATION_RETRY_UNAVAILABLE' });
  assert.equal(requests.length, invalidCount);
  assert.equal(requests.filter((request) => request.pathname.startsWith('/api/v2')).length, 0);
  await stopObservation();
  assert.deepEqual(await retry(selected), { ok: false, code: 'BACKEND_UNAVAILABLE' });

  mode = 'healthy';
  const oldSelected = selection(legacy), oldFirst = await observe(oldSelected);
  assert.ok(oldFirst.state.snapshot.budget); assert.equal(oldFirst.state.snapshot.accounting, undefined);
  const domainReads = () => requests.filter((request) => request.pathname === `/logical-observation/v1/runs/${legacyId}`).length;
  assert.equal(domainReads(), 1);
  await exhaust(); mode = 'healthy';
  assert.deepEqual(await retry(oldSelected), { ok: true });
  const oldResumed = await until(current, (value) => value?.state?.connection === 'streaming', 'Reconnected pinned legacy domain');
  assert.deepEqual(oldResumed.state.snapshot, oldFirst.state.snapshot); assert.equal(domainReads(), 1);
  assert.deepEqual((await facts()).retryStores, [1, 2]); assert.equal((await facts()).stores.length, 2);
  await stopObservation(); await page.reload();
  await page.waitForFunction(() => typeof window.devflowDesktop?.retryRunObservation === 'function');
  assert.deepEqual(await retry(oldSelected), { ok: false, code: 'BACKEND_UNAVAILABLE' });
  const final = await facts();
  for (const channel of Object.keys(final.calls)) assert.ok(!/credential|send-run|confirm-run|pause-run|cancel-run/.test(channel), channel);
  assert.deepEqual(failures, []); assert.ok(requests.every((request) => request.method === 'GET'));
  assert.ok(!JSON.stringify(await page.evaluate(() => window.devflowDesktop.getBackendStatus())).includes(token));
  await page.locator('.wb-shell').waitFor({ state: 'visible', timeout: 15_000 });
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'observation-reconnect-electron.png'), timeout: 60_000 }).catch((failure) => {
    failures.push(`screenshot:${failure.name}`);
  });
  const closed = application.waitForEvent('close', { timeout: 15_000 });
  await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].close());
  await closed; application = undefined;
  await until(() => streams.size, (size) => size === 0, 'No retained test streams');
  passed = true;
  console.log(`Original Electron reconnect boundary passed in ${((performance.now() - started) / 1000).toFixed(3)}s: real IPC/HTTP/SSE, retained logical and legacy stores, lifecycle/identity/protocol refusals. Lifecycle and server are offline fixtures, not Python/installed acceptance.`);
} finally {
  if (!passed) {
    const failureFile = path.join(directory, 'failure.json');
    await writeFile(failureFile, JSON.stringify({ requests, failures,
      elapsedSeconds: (performance.now() - started) / 1000, main: application ? await facts().catch(() => null) : null }, null, 2));
    const diagnostics = path.join(repository, '.local', 'acceptance-diagnostics', `observation-reconnect-${path.basename(directory)}`);
    await mkdir(diagnostics, { recursive: true });
    await cp(failureFile, path.join(diagnostics, 'failure.json'));
  }
  if (application) {
    await other?.close().catch(() => undefined);
    await application.close();
  }
  held?.();
  for (const stream of streams) stream.end();
  await new Promise((resolve) => { server.close(resolve); server.closeAllConnections(); });
  assert.equal(path.dirname(directory), fixtureRoot);
  assert.ok(path.basename(directory).startsWith('devflow-observation-reconnect-'));
  await rm(directory, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
