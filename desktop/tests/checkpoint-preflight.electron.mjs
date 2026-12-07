import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, mkdir, readFile, readdir, rm, stat } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const require = createRequire(import.meta.url);
const execute = promisify(execFile);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const applicationDirectory = process.env.DEVFLOW_TEST_APPLICATION ?? desktop;
const installation = path.join(applicationDirectory, '.backend-runtime');
const root = await mkdtemp(path.join(tmpdir(), 'devflow-preflight-electron-'));
const output = path.resolve(desktop, '../output/playwright');
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_RENDERER_URL;
const failures = [];
const observations = [];
let application;
let page;
const seed = async (profile, mode) => JSON.parse((await execute(path.join(installation, 'python/python.exe'), ['-I',
  path.join(desktop, 'tests/checkpoint-preflight-seed.py'), path.join(installation, 'application'), path.join(profile, 'backend'), mode],
{ encoding: 'utf8', windowsHide: true, timeout: 30_000 })).stdout);
async function snapshot(profile) {
  const files = {};
  for (const suffix of ['', '-wal', '-shm', '-journal']) {
    const file = path.join(profile, `backend/checkpoints.sqlite3${suffix}`);
    const info = await stat(file, { bigint: true }).catch((error) => { if (error.code === 'ENOENT') return null; throw error; });
    if (info) files[suffix] = { bytes: await readFile(file), inode: info.ino, device: info.dev, modified: info.mtimeNs };
  }
  return files;
}
async function launch(profile) {
  application = await electron.launch({ executablePath: require('electron'), args: [applicationDirectory, `--user-data-dir=${profile}`],
    cwd: desktop, env, timeout: 30_000 });
  page = await application.firstWindow();
  page.setDefaultTimeout(15_000);
  page.on('pageerror', (error) => failures.push(error.message));
  await application.evaluate(({ dialog }) => {
    globalThis.preflightDialogs = [];
    dialog.showMessageBox = async (_owner, options) => {
      globalThis.preflightDialogs.push({ type: options.type, message: options.message });
      return { response: 1, checkboxChecked: false };
    };
  });
  const deadline = Date.now() + 30_000;
  let state;
  do {
    state = await page.evaluate(() => window.devflowDesktop?.getBackendStatus());
    if (state && ['ready', 'failed'].includes(state.phase)) return state;
    await page.waitForTimeout(100);
  } while (Date.now() < deadline);
  assert.fail(`Backend status deadline: ${JSON.stringify(state)}`);
}
async function close() {
  await application.close();
  application = undefined;
}
async function refuse(mode) {
  const profile = path.join(root, mode);
  await seed(profile, mode);
  const before = await snapshot(profile);
  if (mode === 'foreign-hot-journal') {
    assert.equal(before['-journal'].bytes.subarray(0, 8).toString('hex'), 'd9d505f920a163d7');
  } else if (mode === 'foreign-closed-wal') assert.deepEqual(Object.keys(before), ['']);
  else assert.ok(before['-wal'].bytes.length > 0);
  const state = await launch(profile);
  assert.equal(state.phase, 'failed', `${mode}: ${JSON.stringify(state)}`);
  assert.equal(state.health, null);
  assert.deepEqual(state.capabilities, []);
  assert.notEqual(state.code, 'BACKEND_STARTUP_TIMEOUT');
  assert.deepEqual(state.backendExit, { observation: 'original_process_exited', instanceId: null, code: 1,
    signal: null, runtimeSafety: 'unverified' });
  assert.equal(state.shutdown, null);
  assert.ok(!JSON.stringify(state).includes(profile));
  assert.deepEqual(await snapshot(profile), before);
  const names = await readdir(path.join(profile, 'backend'));
  assert.equal(names.some((name) => name.startsWith('business.sqlite3') || name === 'artifacts' || name.startsWith('.checkpoint-preflight-')), false);
  assert.deepEqual(await seed(profile, 'leases'), { released: true });
  for (const operation of ['listWorkspaces', 'listSessions']) {
    assert.deepEqual(await page.evaluate((name) => window.devflowDesktop[name]({}), operation), { ok: false, code: 'WORKBENCH_UNAVAILABLE' });
  }
  await page.locator('.wb-backend-status.failed').waitFor();
  assert.equal(await page.getByTestId('persistent-workbench').count(), 0);
  assert.equal(await page.locator('.wb-chat-item').count(), 0);
  assert.equal(await page.locator('.wb-assistant-message').count(), 0);
  assert.equal(await page.locator('.resources-preview-link').count(), 0);
  assert.equal(await page.evaluate(() => localStorage.getItem('devflow.workbench.v1')), null);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  if (mode === 'foreign-hot-journal') {
    await mkdir(output, { recursive: true });
    await page.screenshot({ path: path.join(output, 'checkpoint-preflight-refused.png') });
  }
  observations.push({ mode, code: state.code, exit: state.backendExit.code, preserved: Object.keys(before) });
  await close();
  assert.deepEqual(await snapshot(profile), before);
  console.log(`Verified installed preflight refusal: ${mode}`);
}
try {
  for (const mode of ['foreign-closed-wal', 'foreign-surviving-wal', 'foreign-hot-journal']) await refuse(mode);
  const profile = path.join(root, 'compatible-wal');
  const fixture = await seed(profile, 'compatible-wal');
  const before = await snapshot(profile);
  assert.ok(before['-wal'].bytes.length > 0);
  assert.deepEqual(await seed(profile, 'inspect'), { tables: [], counts: [] });
  assert.deepEqual(await snapshot(profile), before);
  for (let index = 0; index < 2; index++) {
    const state = await launch(profile);
    assert.equal(state.phase, 'ready', JSON.stringify(state));
    assert.equal(state.health, 'healthy');
    assert.equal(state.backendExit, null);
    assert.ok(state.capabilities.includes('workbench.read'));
    assert.equal(state.capabilities.includes('run.control'), false);
    await page.getByTestId('persistent-workbench').waitFor();
    assert.deepEqual((await page.evaluate(() => window.devflowDesktop.listSessions({}))).page.items, []);
    await close();
    assert.deepEqual(await seed(profile, 'inspect'), { tables: fixture.tables, counts: [0, 0] });
    assert.deepEqual(await seed(profile, 'leases'), { released: true });
  }
  assert.deepEqual(failures, []);
  console.log(JSON.stringify({ verified: ['installed_foreign_closed_wal_refusal', 'installed_surviving_wal_refusal',
    'installed_hot_journal_refusal', 'unchanged_source_bytes_identity_mtime', 'no_business_or_artifact_initialization',
    'observed_original_root_exit', 'unavailable_workbench', 'released_both_leases', 'compatible_wal_start_shutdown_restart'],
    observations, build: JSON.parse(await readFile(path.join(installation, 'build.json'), 'utf8')) }));
} catch (error) {
  await mkdir(output, { recursive: true });
  await page?.screenshot({ path: path.join(output, 'checkpoint-preflight-failure.png') }).catch(() => undefined);
  throw error;
} finally {
  if (application) await close();
  assert.equal(path.dirname(root), path.resolve(tmpdir()));
  assert.ok(path.basename(root).startsWith('devflow-preflight-electron-'));
  await rm(root, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
