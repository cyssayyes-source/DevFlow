import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { cp, mkdir, mkdtemp, readFile, readdir, realpath, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:net';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath } from 'node:url';
import { verifyWindowsPackage } from '../scripts/verify-windows-package.mjs';
import { DEFAULT_SETTINGS } from '../src/renderer/features/workbench/settingsDefaults.ts';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const { extractFile } = require('@electron/asar');
assert.equal(process.argv.length, 3, 'Pass the generated immutable package directory');
const desktop = fileURLToPath(new URL('../', import.meta.url)), original = await realpath(process.argv[2]);
assert.equal(path.dirname(original), path.join(desktop, 'release'));
const { manifest } = await verifyWindowsPackage(original);
assert.deepEqual(extractFile(path.join(original, 'resources/app.asar'), path.join('dist', 'electron', 'main', 'index.js')),
  await readFile(path.join(desktop, 'dist/electron/main/index.js')));
const fixtureRoot = path.resolve(desktop, '../.local/test-fixtures');
await mkdir(fixtureRoot, { recursive: true });
const retainedFixtures = (await readdir(fixtureRoot)).filter((name) => name.startsWith('logical-send-installed-'));
if (process.env.DEVFLOW_KEEP_TEST_FIXTURE === '1' && retainedFixtures.length > 0)
  throw new Error(`A retained installed-send fixture already exists: ${path.join(fixtureRoot, retainedFixtures[0])}`);
const temporary = await mkdtemp(path.join(fixtureRoot, 'logical-send-installed-'));
const installed = path.join(temporary, 'application with spaces \u6d4b\u8bd5'), profile = path.join(temporary, 'profile');
const project = path.join(temporary, 'workspace'), evidence = path.join(temporary, 'exit.json');
const output = path.resolve(desktop, '../output/playwright'), marker = 'c111-offline-key';
const diagnostics = path.resolve(desktop, '../.local/acceptance-diagnostics/logical-send-installed');
const sockets = new Set(), records = [], errors = [];
let application, page, passed = false, runId, connectionCount = 0, peerCloses = 0;
const started = performance.now();
// The actual SDK waits for a TLS response. No certificate override, provider response or paid endpoint is used.
const server = createServer((socket) => {
  connectionCount++; sockets.add(socket);
  socket.on('data', (bytes) => {
    if (records.reduce((size, item) => size + item.length, 0) + bytes.length > 32_768) { socket.destroy(); return; }
    records.push(Buffer.from(bytes));
  });
  socket.on('error', () => {});
  socket.on('end', () => socket.end());
  socket.on('close', () => { sockets.delete(socket); peerCloses++; });
});
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const endpoint = `https://127.0.0.1:${server.address().port}/v1`;
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(read, accepts, label, timeout = 30_000) {
  const deadline = performance.now() + timeout;
  let value;
  do { value = await read(); if (accepts(value)) return value; await pause(100); } while (performance.now() < deadline);
  assert.fail(`${label}: ${JSON.stringify(value)}`);
}
const mainFacts = () => application.evaluate(() => structuredClone(globalThis.c111Facts));
function database() {
  const db = new DatabaseSync(path.join(profile, 'backend/business.sqlite3'), { readOnly: true });
  try {
    db.exec('PRAGMA busy_timeout=1000');
    return { runs: db.prepare('SELECT id,status,pause_status,received_input_seq FROM runs').all().map((row) => ({ ...row })),
      claims: db.prepare('SELECT count(*) AS n FROM workspace_claims').get().n,
      finished: db.prepare("SELECT count(*) AS n FROM run_events WHERE type='run.finished'").get().n,
      attempts: db.prepare('SELECT status FROM model_attempts').all().map((row) => ({ ...row })),
      configuration: db.prepare('SELECT budget_limits,deadline_at FROM run_configurations').all().map((row) => ({ ...row })) };
  } finally { db.close(); }
}
async function launch() {
  const env = { ...process.env, PYTHONPATH: 'C:/untrusted', PYTHONHOME: 'C:/untrusted' };
  delete env.ELECTRON_RUN_AS_NODE; delete env.DEVFLOW_RENDERER_URL;
  application = await electron.launch({ executablePath: path.join(installed, 'DevFlow.exe'),
    args: [`--user-data-dir=${profile}`], cwd: temporary, env, timeout: 30_000 });
  page = await application.firstWindow(); page.setDefaultTimeout(15_000);
  await application.evaluate(({ BrowserWindow }) => {
    for (const window of BrowserWindow.getAllWindows()) if (!window.isDestroyed()) window.hide();
  });
  page.on('pageerror', (error) => errors.push(error.message));
  const identity = await application.evaluate(async ({ app, dialog }, { project, evidence }) => {
    const path = process.getBuiltinModule('path');
    const require = process.getBuiltinModule('module').createRequire(path.join(app.getAppPath(), 'package.json'));
    const module = (name) => require(path.join(app.getAppPath(), 'dist/electron/main/backend', name));
    const { GenerationCredentialReader } = module('generationCredentials.js');
    const { LogicalDesktopGenerationClient } = module('generationClient.js');
    const { RunObservationBroker } = module('observationBroker.js');
    const facts = globalThis.c111Facts = { reads: 0, confirms: 0, dialogs: [], backendExit: null, observation: null };
    const read = GenerationCredentialReader.prototype.read, confirm = LogicalDesktopGenerationClient.prototype.confirm;
    GenerationCredentialReader.prototype.read = function(...args) { facts.reads++; return read.apply(this, args); };
    LogicalDesktopGenerationClient.prototype.confirm = function(...args) { facts.confirms++; return confirm.apply(this, args); };
    const observe = RunObservationBroker.prototype.observe;
    RunObservationBroker.prototype.observe = function(request, send) {
      return observe.call(this, request, (update) => {
        if (update.kind === 'state') {
          const state = update.state, snapshot = state.snapshot;
          facts.observation = { stale: state.stale, connection: state.connection, error: state.error,
            runId: snapshot?.run.id, status: snapshot?.run.status, pause: snapshot?.run.pause_status,
            inputSeq: snapshot?.run.received_input_seq, limits: snapshot?.accounting?.limits };
        }
        send(update);
      });
    };
    dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [project] });
    dialog.showMessageBox = async (...args) => {
      const options = args.at(-1); facts.dialogs.push(options.message);
      if (!/Cancel unfinished tasks|Safe shutdown|backend has exited|取消未结束任务|尚未确认安全退出|后端已异常退出/.test(options.message)) throw Error('Unexpected modal');
      return { response: 1, checkboxChecked: false };
    };
    app.once('will-quit', () => process.getBuiltinModule('fs').writeFileSync(evidence, JSON.stringify(facts)));
    return { packaged: app.isPackaged, appPath: app.getAppPath(), userData: app.getPath('userData') };
  }, { project, evidence });
  assert.equal(identity.packaged, true); assert.equal(identity.appPath, path.join(installed, 'resources/app.asar'));
  assert.equal(path.resolve(identity.userData), profile);
  const status = await until(() => page.evaluate(() => window.devflowDesktop?.getBackendStatus()),
    (value) => value?.phase === 'ready', 'Original installed backend readiness', 120_000);
  console.log(JSON.stringify({ installed_backend_startup_elapsed_ms: status.startupElapsedMs,
    capabilities: status.capabilities }));
  for (const capability of ['desktop-profiles.v3', 'desktop-generation.v2', 'desktop-generation.v3', 'logical-observation.v2', 'run.control'])
    assert.ok(status.capabilities.includes(capability), capability);
  assert.ok(!status.capabilities.includes('desktop-profiles.v2')); assert.ok(!status.capabilities.includes('run.recover'));
  const child = await application.evaluate(() => {
    const child = process._getActiveHandles().find((item) => item.constructor.name === 'ChildProcess' && item.spawnargs?.includes('--owner-fd'));
    if (!child || child.exitCode !== null) throw Error('Original child missing');
    child.once('exit', (code, signal) => { globalThis.c111Facts.backendExit = { code, signal }; });
    return { pid: child.pid, executable: child.spawnfile, arguments: child.spawnargs };
  });
  assert.equal(child.executable, path.join(installed, 'resources/backend-runtime/python/python.exe'));
  assert.ok(child.arguments.includes('--desktop-logical-tools-agent')); assert.ok(!child.arguments.includes('--desktop-logical-agent'));
  assert.equal(await page.evaluate(() => typeof window.require), 'undefined');
  return child;
}
async function close(verify = true) {
  const current = application, process = current.process();
  const closed = current.waitForEvent('close', { timeout: 60_000 });
  await current.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().find((item) => !item.isDestroyed())?.close());
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    if (page.isClosed()) break;
    try {
      const dialog = page.locator('.app-native-dialog');
      if (await dialog.count()) {
        const message = await dialog.innerText();
        if (/取消未结束任务并退出|尚未确认安全退出|后端已异常退出|Cancel unfinished tasks|Safe shutdown|backend has exited/i.test(message)) {
          await current.evaluate((_electron, text) => globalThis.c111Facts.dialogs.push(text.slice(0, 500)), message);
          await dialog.getByRole('button').last().click();
        }
      }
    } catch (error) {
      if (page.isClosed()) break;
      throw error;
    }
    if (await current.process().exitCode !== null) break;
    await page.waitForTimeout(100);
  }
  await closed; application = undefined;
  if (!verify) return;
  assert.equal(process.exitCode, 0);
  const facts = JSON.parse(await readFile(evidence, 'utf8'));
  assert.deepEqual(facts.backendExit, { code: 0, signal: null });
  return facts;
}
async function assertNoMarker(root) {
  for (const item of await readdir(root, { withFileTypes: true })) {
    const file = path.join(root, item.name);
    if (item.isDirectory()) await assertNoMarker(file);
    else if (item.isFile()) {
      const bytes = await readFile(file);
      for (const value of [marker, createHash('sha256').update(marker).digest('hex')])
        assert.ok(!bytes.includes(Buffer.from(value)), `Secret persisted in ${item.name}`);
    }
  }
}
try {
  await cp(original, installed, { recursive: true, errorOnExist: true, force: false });
  await mkdir(project); await writeFile(path.join(project, 'original.txt'), 'Original installed workspace');
  const firstChild = await launch(); console.log('Immutable installed logical desktop ready.');
  const session = await page.evaluate(async ({ marker, endpoint, defaults }) => {
    const bridge = window.devflowDesktop;
    const key = await bridge.saveProviderCredential({ protocol: 'openai-compatible', baseUrl: endpoint, apiKey: marker });
    if (!key.ok) throw Error(key.code);
    const selection = await bridge.selectWorkspaceDirectory();
    const workspace = await bridge.createWorkspace({ requestId: 'c111_workspace', selectionId: selection.selectionId, name: 'Installed project' });
    if (workspace.outcome !== 'accepted') throw Error(workspace.code);
    const session = await bridge.createSession({ requestId: 'c111_session', workspaceId: workspace.value.id, title: 'Installed task' });
    if (session.outcome !== 'accepted') throw Error(session.code);
    const data = JSON.parse(localStorage.getItem('devflow.workbench.v1'))
      ?? { version: 1, workspaces: [], conversations: [], activeConversationId: '', settings: defaults };
    Object.assign(data.settings, { locale: 'en', selectedProviderId: 'c111_openai', modelName: 'offline-model', maxLoops: 3,
      generationOptions: { thinking: false, streaming: false }, providers: [{ id: 'c111_openai', providerType: 'openai', name: 'OpenAI',
        protocol: 'openai-compatible', baseUrl: endpoint, credentialEnv: '', credentialRef: key.credentialRef, models: ['offline-model'], enabled: true }] });
    localStorage.setItem('devflow.workbench.v1', JSON.stringify(data)); return session.value;
  }, { marker, endpoint, defaults: DEFAULT_SETTINGS });
  await page.reload(); await page.getByRole('button', { name: session.title, exact: true }).click();
  await page.getByRole('textbox', { name: 'Task description', exact: true }).fill('Inspect original.txt without modifying it');
  assert.equal((await mainFacts()).reads, 0);
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await until(() => records.length, (value) => value > 0, 'Original SDK TLS handshake', 90_000);
  assert.equal(connectionCount, 1); assert.equal(sockets.size, 1);
  assert.equal(records[0][0], 22, 'The actual SDK sent a TLS handshake record');
  assert.ok(!Buffer.concat(records).includes(Buffer.from(marker)));
  const history = await page.evaluate(() => window.devflowDesktop.getGenerationState());
  assert.equal(history.ok, true, JSON.stringify(history)); assert.equal(history.value.attempts.length, 1);
  const originalReceipt = history.value.attempts[0]; runId = originalReceipt.status.run.id;
  assert.equal(originalReceipt.status.run.status, 'queued');
  await until(mainFacts, (facts) => facts.observation?.runId === runId && !facts.observation.stale
    && facts.observation.connection === 'streaming', 'Installed original snapshot and SSE');
  const sent = await mainFacts(); assert.equal(sent.reads, 1); assert.equal(sent.confirms, 1); assert.deepEqual(sent.dialogs, []);
  assert.deepEqual(sent.observation.limits, { mode: 'loop_only.v1', max_loops: 3 });
  await page.getByRole('button', { name: 'Pause', exact: true }).click();
  await until(mainFacts, (facts) => facts.observation?.pause === 'requested' && !facts.observation.stale, 'Installed pause');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await until(mainFacts, (facts) => facts.observation?.pause === 'active' && !facts.observation.stale, 'Installed continue');
  await page.getByRole('textbox', { name: 'Follow-up message', exact: true }).fill('Keep the original file unchanged');
  await page.getByRole('button', { name: 'Send follow-up', exact: true }).click();
  await until(mainFacts, (facts) => facts.observation?.inputSeq === 1 && !facts.observation.stale, 'Installed guidance');
  assert.equal(database().claims, 1); assert.equal(database().finished, 0);
  assert.deepEqual(database().configuration, [{ budget_limits: null, deadline_at: null }]);
  await mkdir(output, { recursive: true }); await page.screenshot({ path: path.join(output, 'logical-send-installed-active.png') });
  const exiting = await close();
  assert.equal(exiting.dialogs.length, 1); assert.equal(exiting.reads, 1); assert.equal(exiting.confirms, 1);
  await until(() => sockets.size, (value) => value === 0, 'Original TCP connection closed');
  const final = database(); assert.equal(final.runs[0].status, 'cancelled'); assert.equal(final.finished, 1); assert.equal(final.claims, 0);
  assert.equal(final.attempts.length, 1); assert.equal(final.attempts[0].status, 'cancelled');
  for (const name of ['backend', 'provider-credentials', 'generation-profiles', 'generation-attempts']) await assertNoMarker(path.join(profile, name));
  assert.equal(await readFile(path.join(project, 'original.txt'), 'utf8'), 'Original installed workspace');
  const secondChild = await launch(); assert.notEqual(secondChild.pid, firstChild.pid);
  await page.getByRole('button', { name: session.title, exact: true }).click();
  await until(mainFacts, (facts) => facts.observation?.runId === runId && facts.observation.status === 'cancelled'
    && !facts.observation.stale, 'Reopened original terminal snapshot');
  const restored = await page.evaluate(() => window.devflowDesktop.getGenerationState());
  assert.equal(restored.ok, true); assert.deepEqual(restored.value.attempts[0].status.run, originalReceipt.status.run);
  const reopened = await mainFacts(); assert.equal(reopened.reads, 0); assert.equal(reopened.confirms, 0); assert.equal(connectionCount, 1);
  await page.screenshot({ path: path.join(output, 'logical-send-installed-reopened.png') });
  await close(); await verifyWindowsPackage(installed, { expectedPayloadSha256: manifest.payload_sha256 });
  assert.deepEqual(errors, []); passed = true;
  console.log(JSON.stringify({ elapsedMs: Math.round(performance.now() - started), payload: manifest.payload_sha256,
    actualPackagedElectron: true, connections: connectionCount, peerCloses, credentialReads: 1, credentialUploads: 1,
    paid: false, modelResponse: false, verified: ['unchanged_payload', 'relocated_asar', 'private_python', 'original_fd3_hmac',
      'single_send', 'real_sdk_tls', 'logical_snapshot_sse', 'pause_continue_guidance', 'active_native_exit_cancel',
      'backend_exit_before_will_quit', 'unique_terminal', 'encrypted_journals', 'same_profile_restart'] }));
} catch (error) {
  console.error('Installed acceptance failed:', { elapsedMs: Math.round(performance.now() - started), error });
  try {
    const state = {
      error: error instanceof Error ? { name: error.name, message: error.message } : String(error),
      elapsedMs: Math.round(performance.now() - started),
      backend: null,
      mainFacts: null,
      pageText: null,
    };
    if (page && !page.isClosed()) {
      state.backend = await page.evaluate(() => window.devflowDesktop.getBackendStatus());
      state.mainFacts = await mainFacts();
      state.pageText = (await page.locator('body').innerText()).slice(0, 8000);
    }
    await mkdir(diagnostics, { recursive: true });
    await writeFile(path.join(diagnostics, 'failure.json'), `${JSON.stringify(state, null, 2)}\n`);
    if (page && !page.isClosed()) {
      await mkdir(output, { recursive: true }); await page.screenshot({ path: path.join(output, 'logical-send-installed-failure.png') });
    }
  } catch (diagnosticError) { console.error('Failure diagnostics unavailable:', diagnosticError); }
  throw error;
} finally {
  if (application) {
    await application.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); });
    try { await close(false); } catch (error) { console.error('Failure cleanup:', error); }
  }
  for (const socket of sockets) socket.destroy();
  await new Promise((resolve) => server.close(resolve));
  assert.equal(path.dirname(temporary), fixtureRoot);
  assert.ok(path.basename(temporary).startsWith('logical-send-installed-'));
  if (process.env.DEVFLOW_KEEP_TEST_FIXTURE !== '1' || passed)
    await rm(temporary, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  else console.log('Retained test fixture:', temporary);
}
