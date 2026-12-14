import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { cp, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { verifyWindowsPackage } from '../scripts/verify-windows-package.mjs';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const execute = promisify(execFile);
assert.equal(process.argv.length, 3, 'Pass one immutable Windows package');
const original = await realpath(process.argv[2]);
const { manifest } = await verifyWindowsPackage(original);
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-installed-memory-'));
const installed = path.join(temporary, 'application with spaces 测试');
const profile = path.join(temporary, 'profile');
const backend = path.join(profile, 'backend');
const runtime = path.join(installed, 'resources', 'backend-runtime');
const exitEvidence = path.join(temporary, 'backend-exit.json');
const sourceFile = 'testing.txt', title = 'Installed selector lesson', content = 'Use the same unittest fixture.';
const saveContent = 'Use the verified unittest selector.';
const env = { ...process.env };
delete env.DEVFLOW_RENDERER_URL;
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_MEMORY_RECALL;
const launches = [], pageErrors = [];
let application, fixture, passed = false, phase = 'package_copy';

async function seed(...args) {
  const { stdout } = await execute(path.join(runtime, 'python/python.exe'), ['-I', '-B',
    fileURLToPath(new URL('./run-observation-seed.py', import.meta.url)),
    path.join(runtime, 'application'), backend, ...args], { encoding: 'utf8', windowsHide: true, timeout: 90_000 });
  return JSON.parse(stdout);
}

async function launch({ delayRunSnapshot = false } = {}) {
  const launch = { phase: 'starting' };
  launches.push(launch);
  const started = performance.now();
  application = await electron.launch({ executablePath: path.join(installed, 'DevFlow.exe'),
    args: [`--user-data-dir=${profile}`], cwd: temporary, env, timeout: 30_000 });
  const page = await application.firstWindow();
  page.setDefaultTimeout(15_000);
  page.on('pageerror', (error) => pageErrors.push(error.message));
  const identity = await application.evaluate(({ app, dialog }) => {
    dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false });
    return { packaged: app.isPackaged, archive: app.getAppPath(), profile: app.getPath('userData') };
  });
  assert.deepEqual(identity, { packaged: true, archive: path.join(installed, 'resources/app.asar'), profile });
  const deadline = performance.now() + 30_000;
  do {
    const status = await page.evaluate(() => window.devflowDesktop.getBackendStatus());
    launch.phase = status.phase;
    launch.error = status.code;
    if (status.phase === 'ready') {
      assert.ok(status.capabilities.includes('memory-candidates.v1'));
      assert.ok(status.capabilities.includes('desktop.owner_watch'));
      launch.readyMs = Math.round(performance.now() - started);
      break;
    }
    if (status.backendExit || performance.now() >= deadline) assert.fail(JSON.stringify({ phase, status }));
    await page.waitForTimeout(100);
  } while (true);
  await application.evaluate(({ app }, evidence) => {
    const child = process._getActiveHandles().find((item) => item.constructor.name === 'ChildProcess'
      && item.spawnargs?.includes('--owner-fd'));
    if (!child || child.exitCode !== null) throw new Error('Original backend child unavailable');
    const fact = { child: child.spawnfile, exit: null };
    child.once('exit', (code, signal) => { fact.exit = { code, signal }; });
    app.once('will-quit', () => process.getBuiltinModule('fs').writeFileSync(evidence, JSON.stringify(fact)));
  }, exitEvidence);
  if (delayRunSnapshot) {
    await application.evaluate(({ app }, runId) => {
      const path = process.getBuiltinModule('path');
      const require = process.getBuiltinModule('module').createRequire(path.join(app.getAppPath(), 'package.json'));
      const { BackendHttpTransport } = require(path.join(app.getAppPath(), 'dist/electron/main/backend/httpTransport.js'));
      const original = BackendHttpTransport.prototype.request;
      let release;
      const wait = new Promise((resolve) => { release = resolve; });
      globalThis.memorySnapshotDelay = { requested: false, restore() {
        BackendHttpTransport.prototype.request = original;
        release();
      } };
      BackendHttpTransport.prototype.request = async function(request, options) {
        if (request.operation === 'getRun' && request.id === runId) {
          globalThis.memorySnapshotDelay.requested = true;
          await wait;
        }
        return original.call(this, request, options);
      };
    }, fixture.runId);
  }
  await page.locator(`[data-session-id="${fixture.sessionId}"]`).click();
  if (delayRunSnapshot) {
    const deadline = performance.now() + 10_000;
    while (!await application.evaluate(() => globalThis.memorySnapshotDelay.requested)) {
      assert.ok(performance.now() < deadline, 'The Run snapshot was not requested');
      await page.waitForTimeout(50);
    }
  }
  await page.getByRole('button', { name: '记忆候选', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: /记忆候选/ });
  if (delayRunSnapshot) {
    await dialog.getByText('暂无待确认的候选。', { exact: true }).waitFor();
    assert.equal(await dialog.getByRole('button', { name: '提出候选', exact: true }).count(), 0);
    await application.evaluate(() => globalThis.memorySnapshotDelay.restore());
  }
  return dialog;
}

async function close() {
  const current = application;
  const process = current.process();
  const closed = current.waitForEvent('close', { timeout: 60_000 });
  await current.evaluate(({ BrowserWindow }) => {
    globalThis.memorySnapshotDelay?.restore();
    const window = BrowserWindow.getAllWindows().find((item) => !item.isDestroyed());
    window?.close();
  });
  await closed;
  application = undefined;
  assert.equal(process.exitCode, 0);
  if (launches.at(-1)?.phase === 'ready') {
    const evidence = JSON.parse(await readFile(exitEvidence, 'utf8'));
    assert.deepEqual(evidence, { child: path.join(runtime, 'python/python.exe'), exit: { code: 0, signal: null } });
    const db = new DatabaseSync(path.join(backend, 'business.sqlite3'), { readOnly: true });
    try { assert.equal(db.prepare('SELECT count(*) FROM workspace_claims').get()['count(*)'], 0); }
    finally { db.close(); }
  }
}

function persisted() {
  const db = new DatabaseSync(path.join(backend, 'business.sqlite3'), { readOnly: true });
  try {
    return {
      candidate: db.prepare('SELECT status,run_id,result_message_id,content FROM memory_candidates').get(),
      memory: db.prepare('SELECT status,scope_id,revision,content FROM memory_records').get(),
      fts: db.prepare("SELECT count(*) AS count FROM memory_records_fts WHERE memory_records_fts MATCH 'selector'").get().count,
      attempts: db.prepare('SELECT count(*) AS count FROM model_attempts').get().count,
    };
  } finally { db.close(); }
}

try {
  await cp(original, installed, { recursive: true, errorOnExist: true, force: false });
  phase = 'seed_terminal_fixture';
  fixture = await seed('memory');
  const file = path.join(profile, 'workspace', sourceFile);
  await writeFile(file, 'Version one');

  phase = 'propose';
  let dialog = await launch({ delayRunSnapshot: true });
  await dialog.getByRole('textbox', { name: '标题', exact: true }).fill(title);
  await dialog.getByRole('textbox', { name: '经验', exact: true }).fill(content);
  await dialog.getByRole('textbox', { name: '适用文件，每行一个工作区相对路径', exact: true }).fill(sourceFile);
  await dialog.getByRole('button', { name: '提出候选', exact: true }).click();
  await dialog.getByText(fixture.resultMessageId, { exact: true }).waitFor();
  assert.equal(persisted().candidate.status, 'candidate');
  assert.equal(persisted().fts, 0);

  phase = 'stale_file';
  await writeFile(file, 'Changed after proposal');
  await dialog.getByRole('button', { name: '接受候选', exact: true }).click();
  await dialog.getByRole('alert').filter({ hasText: '适用文件、工作区配置或相关记忆已变化' }).waitFor();
  assert.equal(persisted().memory, undefined);
  await writeFile(file, 'Version one');
  await close();

  phase = 'resume_and_confirm';
  dialog = await launch();
  await dialog.getByRole('button', { name: new RegExp(title) }).click();
  await dialog.getByText(fixture.resultMessageId, { exact: true }).waitFor();
  await dialog.getByRole('region', { name: '审查记忆候选' }).getByRole('textbox', { name: '经验', exact: true }).fill(saveContent);
  await dialog.getByRole('button', { name: '接受候选', exact: true }).click();
  await dialog.getByRole('status').filter({ hasText: '经验已保存。' }).waitFor();
  await close();

  phase = 'verify';
  const actual = persisted();
  assert.deepEqual({ ...actual.candidate }, { status: 'accepted', run_id: fixture.runId,
    result_message_id: fixture.resultMessageId, content: null });
  assert.deepEqual({ ...actual.memory }, { status: 'active', scope_id: fixture.workspaceId, revision: 1, content: saveContent });
  assert.equal(actual.fts, 1);
  assert.equal(actual.attempts, 0);
  assert.deepEqual(pageErrors, []);
  await verifyWindowsPackage(installed, { expectedPayloadSha256: manifest.payload_sha256 });
  passed = true;
} catch (error) {
  console.error('Primary fixture failure:', error);
  throw error;
} finally {
  try { if (application) await close(); }
  finally {
    console.log(JSON.stringify({ passed, phase, launches, payloadSha256: manifest.payload_sha256, fixtureDirectory: temporary }));
    if (passed) {
      assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
      assert.ok(path.basename(temporary).startsWith('devflow-installed-memory-'));
      await rm(temporary, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
    }
  }
}
