import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { cp, lstat, mkdtemp, mkdir, readFile, realpath, readdir, rename, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { DEFAULT_SETTINGS } from '../src/renderer/features/workbench/settingsDefaults.ts';
import { compileBackend } from '../scripts/compile-backend.mjs';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = fileURLToPath(new URL('../', import.meta.url));
const repository = execFileSync('git', ['rev-parse', '--show-toplevel'], { cwd: desktop, encoding: 'utf8', windowsHide: true }).trim();
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? path.join(repository, '.venv/Scripts/python.exe');
const interpreter = execFileSync(python, ['-I', '-B', '-c', 'import sys;print(sys._base_executable)'], { encoding: 'utf8', windowsHide: true }).trim();
// Archive an immutable source tree, including an explicitly selected repair candidate.
const baseline = execFileSync('git', ['rev-parse', '--verify', `${process.env.DEVFLOW_ACCEPTANCE_REVISION ?? 'HEAD'}^{tree}`],
  { cwd: repository, encoding: 'utf8', windowsHide: true }).trim();
const keepFixture = process.env.DEVFLOW_KEEP_TEST_FIXTURE === '1';
assert.ok(process.argv.length <= 3 && process.argv.slice(2).every((argument) => ['--question', '--repair', '--repair-deny', '--repair-test-fails', '--repair-live'].includes(argument)));
const question = process.argv.includes('--question');
const repair = ({ '--repair': 'approve', '--repair-deny': 'deny', '--repair-test-fails': 'test-fails',
  '--repair-live': 'live' })[process.argv[2]];
const live = repair === 'live';
const liveCredential = live ? execFileSync(python, ['-I', '-B', '-c',
  'from pathlib import Path; import sys; sys.path.insert(0, sys.argv[2]); from tests.models.live_probe import read_probe_secret; sys.stdout.write(read_probe_secret(Path(sys.argv[1]), "deepseek"))',
  path.join(repository, 'APIKEY.txt'), repository], { cwd: repository, encoding: 'utf8', windowsHide: true }).trim() : null;
const fixtureRoot = path.join(repository, '.local', 'test-fixtures');
await mkdir(fixtureRoot, { recursive: true });
assert.equal(await realpath(fixtureRoot), path.join(await realpath(repository), '.local', 'test-fixtures'));
const retained = path.join(fixtureRoot, 'logical-send-source-retained');
if (keepFixture) {
  const occupied = await lstat(retained).catch((error) => {
    if (error.code !== 'ENOENT') throw error;
  });
  assert.ok(!occupied, `A complete fixture is already retained at ${retained}`);
}
const directory = await mkdtemp(path.join(fixtureRoot, 'devflow-electron-send-'));
const appRoot = path.join(directory, 'application'), runtime = path.join(appRoot, '.backend-runtime');
const sourceRoot = path.join(directory, 'source'), profile = path.join(directory, 'profile'), project = path.join(directory, 'workspace');
const output = path.resolve(desktop, '../output/playwright');
const dist = process.env.DEVFLOW_ACCEPTANCE_DESKTOP_DIST ?? path.join(desktop, 'dist');
const diagnosticStartup = process.env.DEVFLOW_ACCEPTANCE_STARTUP_DIAGNOSTIC === '1';
let application, page, runId, childPid;
const errors = [], started = performance.now();
const marker = 'c110-offline-key';
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(read, predicate, label, timeout = 30_000) {
  const deadline = performance.now() + timeout;
  let value;
  do { value = await read(); if (predicate(value)) return value; await pause(100); } while (performance.now() < deadline);
  assert.fail(`${label}: ${JSON.stringify(value)}`);
}
async function transport() {
  try { return JSON.parse(await readFile(path.join(directory, 'transport.json'), 'utf8')); }
  catch (error) { if (error.code === 'ENOENT') return null; throw error; }
}
function database() {
  const db = new DatabaseSync(path.join(profile, 'backend/business.sqlite3'), { readOnly: true });
  try { db.exec('PRAGMA busy_timeout=1000'); return {
    runs: db.prepare('SELECT id,status,pause_status,received_input_seq FROM runs').all().map((row) => ({ ...row })),
    claims: db.prepare('SELECT count(*) AS n FROM workspace_claims').get().n,
    finished: db.prepare("SELECT count(*) AS n FROM run_events WHERE type='run.finished'").get().n,
    configurations: db.prepare('SELECT budget_limits,deadline_at FROM run_configurations').all().map((row) => ({ ...row })),
    ...(repair ? {
      terminal: db.prepare('SELECT status,stop_reason,validation_status,result_message_id FROM runs').get(),
      tools: db.prepare('SELECT id,operation,status,adopted FROM tool_calls ORDER BY rowid').all(),
      files: db.prepare('SELECT path,status FROM file_changes ORDER BY rowid').all(),
      patches: db.prepare('SELECT count(*) AS n FROM patch_authorizations').get().n,
      processes: db.prepare('SELECT count(*) AS n FROM process_authorizations').get().n,
      validations: db.prepare('SELECT r.call_id,r.observed_result,v.document FROM validation_records r JOIN validation_requests v USING(call_id)').all(),
    } : {}),
    ...(question ? { questions: db.prepare('SELECT id,revision,status,answer_input_id FROM questions').all().map((row) => ({ ...row })),
      inputs: db.prepare('SELECT id,question_id,question_revision,status,payload FROM run_input_entries').all().map((row) => ({ ...row })),
      intents: db.prepare('SELECT id,question_id,status,dispatch_segment_id FROM question_resume_intents').all().map((row) => ({ ...row })),
      resumes: db.prepare("SELECT count(*) AS n FROM graph_segments WHERE operation='resume'").get().n,
      applications: db.prepare('SELECT count(*) AS n FROM input_applications').get().n } : {}),
  }; } finally { db.close(); }
}
function checkpointDigest() {
  const db = new DatabaseSync(path.join(profile, 'backend/checkpoints.sqlite3'), { readOnly: true });
  try {
    db.exec('PRAGMA busy_timeout=1000');
    return createHash('sha256').update(JSON.stringify(['checkpoints', 'writes'].map((table) =>
      db.prepare(`SELECT * FROM ${table} ORDER BY rowid`).all()))).digest('hex');
  } finally { db.close(); }
}
async function launch() {
  const env = { ...process.env }; delete env.ELECTRON_RUN_AS_NODE; delete env.DEVFLOW_RENDERER_URL;
  application = await electron.launch({ executablePath: require('electron'), args: [appRoot, `--user-data-dir=${profile}`],
    cwd: directory, env, timeout: 30_000 });
  page = await application.firstWindow(); page.setDefaultTimeout(15_000);
  page.on('pageerror', (error) => errors.push(error.message));
  await until(async () => {
    const state = await page.evaluate(() => window.devflowDesktop?.getBackendStatus());
    assert.notEqual(state?.phase, 'failed', state?.code);
    return state;
  }, (state) => state?.phase === 'ready', 'Backend ready', diagnosticStartup ? 135_000 : 30_000);
  const status = await page.evaluate(() => window.devflowDesktop.getBackendStatus());
  for (const capability of ['desktop-profiles.v3', 'desktop-generation.v2', 'desktop-generation.v3', 'logical-observation.v2', 'run.control']) {
    assert.ok(status.capabilities.includes(capability), `Missing normal desktop capability: ${capability}`);
  }
  assert.equal(status.capabilities.includes('run.recover'), false);
  childPid = await application.evaluate(() => process._getActiveHandles().find((item) => item.constructor.name === 'ChildProcess'
    && item.spawnargs?.includes('--owner-fd'))?.pid);
  assert.ok(childPid);
  return page;
}
async function mainFacts() { return application.evaluate(() => structuredClone(globalThis.c110Facts)); }
async function close() {
  const current = application;
  const closed = current.waitForEvent('close', { timeout: 60_000 });
  await current.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().find((window) => !window.isDestroyed())?.close());
  await closed;
  application = undefined;
}
async function assertNoMarker(root) {
  for (const item of await readdir(root, { withFileTypes: true })) {
    const file = path.join(root, item.name);
    if (item.isDirectory()) await assertNoMarker(file);
    else if (item.isFile()) {
      const bytes = await readFile(file);
      for (const secret of [marker, ...(liveCredential ? [liveCredential] : [])]) {
        assert.ok(!bytes.includes(Buffer.from(secret)), `Plaintext secret in ${item.name}`);
        assert.ok(!bytes.includes(Buffer.from(createHash('sha256').update(secret).digest('hex'))), `Secret digest in ${item.name}`);
      }
    }
  }
}
try {
  const temp = path.join(directory, 'tmp');
  await mkdir(temp);
  Object.assign(process.env, { TEMP: temp, TMP: temp, TMPDIR: temp });
  await mkdir(runtime, { recursive: true }); await mkdir(sourceRoot); await mkdir(project);
  await writeFile(path.join(project, 'original.txt'), 'Original workspace');
  const calculator = path.join(project, 'calculator.py');
  const before = '# User note: retain this comment.\ndef add(a, b):\n    return a - b\n';
  const after = before.replace('return a - b', 'return a + b');
  const projectInterpreter = path.join(project, '.venv/Scripts/python.exe');
  if (repair) {
    await writeFile(calculator, before);
    await writeFile(path.join(project, 'test_calculator.py'), 'import unittest\nfrom calculator import add\n\nclass CalculatorTest(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), ' + (repair === 'test-fails' ? '6' : '5') + ')\n');
    await mkdir(path.join(project, '.devflow-validation'));
    await mkdir(path.join(project, '.git'));
    await writeFile(path.join(project, '.git/fixture-marker'), 'Excluded from validation');
  }
  const pythonSource = path.dirname(await realpath(interpreter));
  await cp(pythonSource, path.join(runtime, 'python'), { recursive: true, errorOnExist: true, force: false,
    filter: (entry) => !path.relative(pythonSource, entry).split(path.sep).some((part) => ['__pycache__', 'site-packages'].includes(part)) && !entry.endsWith('.pyc') });
  await writeFile(path.join(runtime, 'build.json'), JSON.stringify({ owner: 'devflow-desktop-runtime', format: 1,
    platform: process.platform, python_sha256: createHash('sha256').update(await readFile(path.join(runtime, 'python/python.exe'))).digest('hex') }));
  const archive = path.join(directory, 'source.tar');
  execFileSync('git', ['archive', '--format=tar', '--output', archive, baseline, 'backend/src/devflow', 'backend/migrations', 'contracts'], { cwd: repository, windowsHide: true });
  execFileSync('tar', ['-xf', archive, '-C', sourceRoot], { windowsHide: true });
  const source = path.join(sourceRoot, 'backend/src/devflow'), bridge = path.join(runtime, 'application/devflow');
  if (repair) {
    const prepareProject = 'from pathlib import Path; import sys; from tests.integration.test_process_validation import ValidationProcessFixture; ValidationProcessFixture().private_interpreter(Path(sys.argv[1]), clean=True, repository=Path(sys.argv[2]))';
    execFileSync(python, ['-B', '-c', prepareProject, path.join(project, '.venv'), sourceRoot],
      { cwd: repository, env: { ...process.env, PYTHONPATH: path.join(sourceRoot, 'backend/src') }, windowsHide: true });
    execFileSync(projectInterpreter, ['-I', '-B', '-c', 'from devflow.tools.unittest_runner import runner_path; runner_path()'],
      { cwd: project, windowsHide: true });
  }
  await mkdir(bridge, { recursive: true });
  await writeFile(path.join(bridge, '__init__.py'), `import sys,importlib.util\nsys.path[:0]=[${JSON.stringify(sourceRoot)},${JSON.stringify(path.join(repository, '.venv/Lib/site-packages'))}]\n`
    + `__path__=[${JSON.stringify(bridge)},${JSON.stringify(source)}]\n__file__=${JSON.stringify(path.join(source, '__init__.py'))}\n`
    + `__spec__=importlib.util.spec_from_file_location('devflow',__file__,submodule_search_locations=__path__)\n__loader__=__spec__.loader\n`);
  await writeFile(path.join(bridge, '__main__.py'), `import importlib.util,runpy\nspec=importlib.util.spec_from_file_location('c110_transport',${JSON.stringify(path.join(desktop, 'tests/fixtures/logical-electron-transport.py'))})\n`
    + `fixture=importlib.util.module_from_spec(spec)\nspec.loader.exec_module(fixture)\n`
    + (repair ? `repair=runpy.run_path(${JSON.stringify(path.join(desktop, 'tests/fixtures/logical-electron-repair.py'))})['install'](${JSON.stringify(directory)},${JSON.stringify(repair)})\n` : 'repair=None\n')
    + `fixture.install(${JSON.stringify(directory)},question=${question ? 'True' : 'False'},repair_transport=repair,repair_live=${live ? 'True' : 'False'})\nrunpy.run_path(${JSON.stringify(path.join(source, '__main__.py'))},run_name='__main__')\n`);
  // Match production's checked-hash bytecode instead of recompiling the copied
  // standard library and archived application during the startup deadline.
  await compileBackend(path.join(runtime, 'python/python.exe'), runtime);
  execFileSync(path.join(runtime, 'python/python.exe'), ['-I', '-B', '-m', 'compileall', '-q',
    '--invalidation-mode', 'checked-hash', sourceRoot], { windowsHide: true, timeout: 120_000 });
  const mainURL = pathToFileURL(path.join(dist, 'electron/main/index.js')).href;
  const readerURL = pathToFileURL(path.join(dist, 'electron/main/backend/generationCredentials.js')).href;
  const observationURL = pathToFileURL(path.join(dist, 'electron/main/backend/observationBroker.js')).href;
  const backendURL = pathToFileURL(path.join(dist, 'electron/main/backend/ownedBackend.js')).href;
  await writeFile(path.join(appRoot, 'package.json'), JSON.stringify({ name: 'devflow-source-acceptance', type: 'module', main: 'entry.mjs' }));
  await writeFile(path.join(appRoot, 'entry.mjs'), `import { dialog,ipcMain } from 'electron';\nimport { GenerationCredentialReader } from ${JSON.stringify(readerURL)};\n`
    + `import { RunObservationBroker } from ${JSON.stringify(observationURL)};\n`
    + `const facts=globalThis.c110Facts={reads:0,dialogs:[],calls:{},historyReplies:[],observationEpoch:0};\nconst read=GenerationCredentialReader.prototype.read;\n`
    + `GenerationCredentialReader.prototype.read=function(...args){facts.reads++;return read.apply(this,args)};\n`
    + `const observe=RunObservationBroker.prototype.observe;RunObservationBroker.prototype.observe=function(request,send){const epoch=++facts.observationEpoch;return observe.call(this,request,(update)=>{if(update.kind==='state'){const s=update.state;facts.observation={epoch,stale:s.stale,connection:s.connection,error:s.error,runId:s.snapshot?.run.id,status:s.snapshot?.run.status,pause:s.snapshot?.run.pause_status,question:s.snapshot?.question,inputSeq:s.snapshot?.run.received_input_seq,limits:s.snapshot?.accounting?.limits}};send(update)})};\n`
    + `const handle=ipcMain.handle.bind(ipcMain);ipcMain.handle=(name,listener)=>handle(name,async(...args)=>{facts.calls[name]=(facts.calls[name]??0)+1;const result=await listener(...args);if(name==='generation:state')facts.historyReplies.push(result.ok?'ok':result.code);if(name==='backend:answer-question')facts.answer={request:args[1],result};if(name==='backend:decide-approval')facts.approval={request:args[1],result};return result});\n`
    + `dialog.showOpenDialog=async()=>({canceled:false,filePaths:[${JSON.stringify(project)}]});\n`
    + `dialog.showMessageBox=async(...args)=>{const options=args.at(-1);facts.dialogs.push(options.message);if(!/Cancel unfinished tasks|Safe shutdown|backend has exited|取消未结束任务|尚未确认安全退出|后端已异常退出/.test(options.message))throw Error('Unexpected modal');return {response:1,checkboxChecked:false}};\n`
    + (diagnosticStartup ? `const {OwnedBackend}=await import(${JSON.stringify(backendURL)});\nconst launch=OwnedBackend.launch;\nOwnedBackend.launch=(target,negotiation,options)=>launch.call(OwnedBackend,target,negotiation,{...options,startupTimeoutMs:120_000});\n` : '')
    + `await import(${JSON.stringify(mainURL)});\n`);
  await launch();
  console.log(`Original Electron and published named-tool backend ready: ${baseline}`);
  const setup = await page.evaluate(async ({ marker, defaults, repair }) => {
    const bridge = window.devflowDesktop;
    const provider = repair === 'live' ? { id: 'c110_deepseek', providerType: 'deepseek', name: 'DeepSeek',
      protocol: 'openai-compatible', baseUrl: 'https://api.deepseek.com/v1', credentialEnv: '',
      apiKey: marker, models: ['deepseek-flash'], enabled: true }
      : { id: 'c110_openai', providerType: 'openai', name: 'OpenAI', protocol: 'openai-compatible',
        baseUrl: 'https://example.invalid/v1', credentialEnv: '', apiKey: marker, models: ['offline-model'], enabled: true };
    const credential = await bridge.saveProviderCredential({ protocol: provider.protocol, baseUrl: provider.baseUrl, apiKey: provider.apiKey });
    if (!credential.ok) throw new Error(credential.code);
    const selection = await bridge.selectWorkspaceDirectory();
    const workspace = await bridge.createWorkspace({ requestId: 'c110_workspace', name: 'Offline acceptance', selectionId: selection.selectionId });
    if (workspace.outcome !== 'accepted') throw new Error(workspace.code);
    const session = await bridge.createSession({ requestId: 'c110_session', workspaceId: workspace.value.id, title: 'Original Electron task' });
    if (session.outcome !== 'accepted') throw new Error(session.code);
    const data = JSON.parse(localStorage.getItem('devflow.workbench.v1'))
      ?? { version: 1, workspaces: [], conversations: [], activeConversationId: '', settings: defaults };
    const configuredProvider = { ...provider, credentialRef: credential.credentialRef };
    delete configuredProvider.apiKey;
    Object.assign(data.settings, { locale: 'en', selectedProviderId: provider.id,
      modelName: repair === 'live' ? 'deepseek-flash' : 'offline-model', maxLoops: repair === 'deny' ? 3 : repair ? 7 : 2,
      generationOptions: { thinking: false, streaming: false }, providers: [configuredProvider] });
    localStorage.setItem('devflow.workbench.v1', JSON.stringify(data));
    return { workspace: workspace.value, session: session.value };
  }, { marker: liveCredential ?? marker, defaults: DEFAULT_SETTINGS, repair });
  await page.reload();
  await page.getByRole('button', { name: setup.session.title, exact: true }).click();
  if (repair) {
    await page.getByRole('button', { name: 'Workspace validation', exact: true }).click();
    await page.getByRole('button', { name: 'Add required test scope' }).click();
    await page.getByLabel('Python interpreter', { exact: true }).fill(projectInterpreter);
    await page.getByLabel('Test directory', { exact: true }).fill('.');
    await page.getByLabel('File pattern', { exact: true }).fill('test_calculator.py');
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await page.getByText('Validation settings saved', { exact: true }).waitFor();
    await page.keyboard.press('Escape');
  }
  await page.getByRole('textbox', { name: 'Task description', exact: true }).fill(repair
    ? 'Read calculator.py, fix add() to return the sum, retain my existing comment, and run the configured project test.'
    : 'Inspect original.txt without changing it');
  assert.equal((await mainFacts()).reads, 0);
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  console.log('Clicked original workbench Send.');
  await until(transport, (state) => live ? state?.requests >= 1 : repair ? state?.roles?.length >= 1 : state?.requests === 1,
    'Original SDK request', 90_000);
  const followUp = page.getByRole('textbox', { name: /^(Follow-up message|补充要求)$/ });
  if (repair) {
    const resolve = page.getByRole('button', { name: /^(Check original send result|查询原发送结果)$/ });
    await followUp.or(resolve).first().waitFor({ timeout: 90_000 });
    if (await resolve.isVisible()) await resolve.click();
  }
  await followUp.waitFor({ timeout: repair ? 90_000 : 15_000 });
  const generationState = () => page.evaluate(() => window.devflowDesktop.getGenerationState());
  const created = repair ? await until(generationState, (value) => value.code !== 'GENERATION_BUSY',
    'Read original attempt after receipt lookup', 45_000) : await generationState();
  assert.equal(created.ok, true, JSON.stringify(created)); assert.equal(created.value.attempts.length, 1);
  if (repair) {
    const observed = await until(mainFacts, (facts) => Boolean(facts.observation?.runId), 'Original run observed');
    runId = observed.observation.runId;
    assert.deepEqual(database().runs.map((run) => run.id), [runId]);
  } else {
    runId = created.value.attempts[0].status.run.id;
    assert.equal(created.value.attempts[0].status.run.status, 'queued', 'Creation receipt is immutable history');
  }
  const initial = await mainFacts();
  assert.equal(initial.reads, 1); assert.equal(initial.calls['generation:send-run'], 1); assert.deepEqual(initial.dialogs, []);
  assert.equal(initial.calls['generation:confirm-run'], undefined);
  if (repair) {
    const dock = page.locator('.wb-composer-interactions');
    await dock.getByRole('heading', { name: /^(Tool approval|工具审批)$/ }).waitFor({ timeout: 150_000 });
    await dock.getByText('apply_patch', { exact: true }).waitFor();
    await dock.getByText('-    return a - b', { exact: false }).waitFor();
    assert.equal(await readFile(calculator, 'utf8'), before);
    assert.deepEqual(database().tools.map(({ operation, status }) => [operation, status]),
      [['read_file', 'succeeded'], ['apply_patch', 'planned']]);
    assert.equal(database().patches, 0);
    const rectangles = await page.evaluate(() => [
      document.querySelector('.wb-composer-interactions').getBoundingClientRect().bottom,
      document.querySelector('#server-session-draft').getBoundingClientRect().top,
    ]);
    assert.ok(rectangles[0] <= rectangles[1], 'Approval must be above the composer');
    await mkdir(output, { recursive: true });
    await page.screenshot({ path: path.join(output, 'logical-repair-' + repair + '-approval.png'), timeout: 60_000 });
    const approve = dock.getByRole('button', { name: /^(Approve this call|批准此次调用)$/ });
    const deny = dock.getByRole('button', { name: /^(Deny|拒绝)$/ });
    await (repair === 'deny' ? deny : approve).click();
    const firstDecision = await until(mainFacts, (state) => state.approval?.result?.outcome === 'accepted', 'Patch decision');
    if (repair !== 'deny') {
      const repeat = await page.evaluate((request) => window.devflowDesktop.decideApproval(request), firstDecision.approval.request);
      assert.deepEqual(repeat, firstDecision.approval.result);
      const processTool = dock.getByText('execute_process', { exact: true });
      await until(async () => {
        const error = await readFile(path.join(directory, 'repair-error.json'), 'utf8').catch((failure) => {
          if (failure.code === 'ENOENT') return null;
          throw failure;
        });
        assert.equal(error, null, 'Graph failed before process approval');
        return processTool.isVisible();
      }, Boolean, 'Project test approval', 150_000);
      assert.equal(await readFile(calculator, 'utf8'), after);
      assert.equal(database().patches, 1);
      assert.equal(database().processes, 0);
      await approve.click();
    }
    const final = await until(async () => {
      const { terminal, finished, validations } = database();
      const failure = await readFile(path.join(directory, 'repair-error.json'), 'utf8').catch((error) => {
        if (error.code === 'ENOENT') return null;
        throw error;
      });
      if (failure) assert.fail(failure);
      return { terminal, finished, records: validations.length };
    }, (state) => state.finished === 1, 'Repair terminal state', 300_000);
    const evidence = database();
    assert.equal(evidence.claims, 0);
    assert.ok(final.terminal.result_message_id);
    const expectedSuccess = repair === 'approve' || live;
    assert.equal(final.terminal.status, expectedSuccess ? 'succeeded' : 'failed', JSON.stringify(final.terminal));
    assert.equal(final.terminal.validation_status, expectedSuccess ? 'passed' : 'failed');
    if (repair === 'test-fails') assert.equal(final.terminal.stop_reason, 'REQUIRED_VALIDATION_FAILED');
    if (repair === 'deny') {
      assert.equal(final.terminal.stop_reason, 'MODEL_LOOP_LIMIT_REACHED');
      assert.equal(evidence.tools.at(-1).status, 'denied');
      assert.equal(evidence.patches, 0);
      assert.equal(evidence.processes, 0);
      assert.equal(evidence.validations.length, 0);
      assert.equal(await readFile(calculator, 'utf8'), before);
    } else {
      assert.deepEqual(evidence.files.map(({ path, status }) => ({ path, status })), [{ path: 'calculator.py', status: 'applied' }]);
      assert.equal(evidence.patches, 1);
      assert.equal(evidence.processes, 1);
      assert.equal(evidence.validations.length, 1);
      assert.equal(evidence.validations[0].call_id, evidence.tools.at(-1).id);
      const observed = JSON.parse(evidence.validations[0].observed_result);
      assert.equal(observed.report_verified, true);
      assert.equal(observed.counts.tests, 1);
      assert.equal(observed.counts.failures, expectedSuccess ? 0 : 1);
      assert.equal(JSON.parse(evidence.validations[0].document).arguments.command.executable, projectInterpreter);
      assert.equal(await readFile(calculator, 'utf8'), after);
    }
    const reply = page.getByRole('article', { name: /^(Formal result|正式结果)$/ });
    await reply.waitFor();
    const content = reply.getByText(/^(View content|查看正文)$/);
    if (await content.count()) await content.click();
    if (expectedSuccess) {
      if (live) await reply.getByText(/configured project test passed/i).waitFor();
      else await reply.getByText('The configured project test passed.', { exact: false }).waitFor();
    }
    else {
      await reply.getByText(/Required project tests failed/, { exact: false }).waitFor();
      assert.doesNotMatch(await reply.innerText(), /The configured project test passed/);
    }
    await page.screenshot({ path: path.join(output, 'logical-repair-' + repair + '-result.png'), timeout: 60_000 });
    await close();
    assert.deepEqual(errors, []);
    const facts = await transport();
    assert.deepEqual(facts.errors, []);
    if (!live) assert.equal(facts.roles.length, repair === 'deny' ? 3 : 7);
    else assert.ok(facts.requests >= 1 && facts.requests <= 10);
    assert.equal(facts.closes, live ? facts.requests : facts.roles.length);
    if (live) await assertNoMarker(profile);
    console.log(JSON.stringify({ baseline, scenario: repair, terminal: final.terminal, modelRequests: live ? facts.requests : facts.roles.length,
      finalizationRefusal: final.failure?.code ?? null, elapsedMs: Math.round(performance.now() - started),
      sourceElectron: true, diagnosticStartup, installedArtifact: false, paid: live }));
  } else {
  if (question) {
    await until(mainFacts, (value) => value.observation?.question?.status === 'pending'
      && value.observation.runId === runId && !value.observation.stale && value.observation.connection === 'streaming', 'Original human wait', 120_000);
    await page.getByRole('heading', { name: 'Answer question', exact: true }).waitFor();
    assert.equal(await page.getByRole('radio', { checked: true }).count(), 0);
    const originalQuestion = (await mainFacts()).observation.question;
    const layout = await page.evaluate(() => {
      const dock = document.querySelector('.wb-composer-interactions');
      const draft = document.querySelector('textarea[aria-label="Follow-up message"]');
      return { dock: dock?.getBoundingClientRect().toJSON(), draft: draft?.getBoundingClientRect().toJSON(),
        overflow: document.documentElement.scrollWidth > window.innerWidth };
    });
    assert.ok(layout.dock && layout.draft); assert.ok(layout.dock.bottom <= layout.draft.top);
    assert.equal(layout.overflow, false);
    await page.getByRole('button', { name: 'Submit answer', exact: true }).click();
    await page.locator('.hitl-error').waitFor();
    assert.equal((await mainFacts()).calls['backend:answer-question'], undefined);
    await page.getByRole('button', { name: 'Pause', exact: true }).click();
    await until(mainFacts, (value) => value.observation?.pause === 'paused' && !value.observation.stale, 'Paused original question', 30_000);
    const checkpoint = checkpointDigest();
    await page.getByRole('radiogroup', { name: 'Target' }).getByRole('radio', { name: 'Read original file', exact: true }).check();
    await mkdir(output, { recursive: true });
    await page.screenshot({ path: path.join(output, 'logical-question-source-pending.png') });
    await page.getByRole('button', { name: 'Submit answer', exact: true }).click();
    const answered = await until(mainFacts, (value) => value.answer?.result.outcome === 'accepted'
      && value.observation?.question?.status === 'answered' && !value.observation.stale, 'Original answered question');
    assert.equal(answered.calls['backend:answer-question'], 1); assert.deepEqual(answered.dialogs, []);
    const receipt = answered.answer.result.receipt;
    assert.equal(receipt.input.question_id, originalQuestion.question_id);
    assert.equal(receipt.input.question_revision, originalQuestion.question_revision);
    assert.deepEqual(receipt.input.values, { target: 'Read original file' });
    const pending = database();
    assert.equal(pending.runs[0].pause_status, 'paused'); assert.equal(pending.inputs.length, 1);
    assert.equal(pending.inputs[0].status, 'received'); assert.equal(pending.inputs[0].question_id, originalQuestion.question_id);
    assert.equal(pending.questions[0].answer_input_id, pending.inputs[0].id);
    assert.equal(pending.intents.length, 1); assert.equal(pending.intents[0].id, receipt.resume_intent_id);
    assert.equal(pending.intents[0].status, 'pending'); assert.equal(pending.resumes, 0); assert.equal(pending.applications, 0);
    assert.equal(checkpointDigest(), checkpoint); assert.equal((await transport()).requests, 1);
    const priorEpoch = (await mainFacts()).observationEpoch;
    await page.reload(); await page.getByRole('button', { name: setup.session.title, exact: true }).click();
    await until(mainFacts, (value) => value.observation?.epoch > priorEpoch && value.observation.runId === runId
      && value.observation.pause === 'paused' && value.observation.question?.question_id === originalQuestion.question_id
      && value.observation.question.question_revision === originalQuestion.question_revision
      && value.observation.question.status === 'answered' && !value.observation.stale
      && value.observation.connection === 'streaming', 'Reloaded original answer');
    assert.equal((await mainFacts()).calls['backend:answer-question'], 1);
    assert.equal(checkpointDigest(), checkpoint); assert.equal(database().resumes, 0);
    await page.screenshot({ path: path.join(output, 'logical-question-source-answered.png') });
    assert.equal(database().claims, 1); assert.equal(database().finished, 0);
    await close();
    const stopped = database(); assert.equal(stopped.inputs[0].status, 'not_applied');
    assert.equal(stopped.resumes, 0); assert.equal(stopped.applications, 0);
    assert.equal(stopped.questions[0].id, originalQuestion.question_id); assert.equal(stopped.questions[0].status, 'answered');
    assert.equal(stopped.questions[0].answer_input_id, receipt.input.id); assert.equal(checkpointDigest(), checkpoint);
  } else {
  await page.getByRole('button', { name: 'Pause', exact: true }).click();
  await until(database, (state) => state.runs[0]?.pause_status === 'requested', 'Original pause');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await until(database, (state) => state.runs[0]?.pause_status === 'active', 'Original continue');
  await page.getByRole('textbox', { name: 'Follow-up message', exact: true }).fill('Keep the original workspace');
  await page.getByRole('button', { name: 'Send follow-up', exact: true }).click();
  await until(database, (state) => state.runs[0]?.received_input_seq === 1, 'Original guidance');
  const observed = await until(mainFacts, (value) => value.observation?.runId === runId && !value.observation.stale
    && value.observation.connection === 'streaming' && value.observation.inputSeq === 1, 'Synchronized original input observation');
  assert.deepEqual(observed.observation.limits, { mode: 'loop_only.v1', max_loops: 2 });
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'logical-send-source-active.png') });
  await page.getByRole('button', { name: 'Cancel task', exact: true }).click();
  await until(transport, (state) => state?.closes === 1, 'Original SDK close');
  const held = database();
  assert.equal(held.runs[0].status, 'cancelling'); assert.equal(held.claims, 1); assert.equal(held.finished, 0);
  assert.deepEqual(held.configurations, [{ budget_limits: null, deadline_at: null }]);
  const exit = close();
  await until(mainFacts, (value) => value.dialogs.length === 1, 'Native managed exit');
  await pause(300);
  assert.equal(page.isClosed(), false); assert.equal(database().claims, 1);
  await writeFile(path.join(directory, 'release-close'), 'release original close');
  await exit;
  }
  const final = database();
  assert.equal(final.runs[0].status, 'cancelled'); assert.equal(final.claims, 0); assert.equal(final.finished, 1);
  assert.deepEqual(await transport(), { requests: 1, closes: 1, released: true });
  assert.equal(await readFile(path.join(project, 'original.txt'), 'utf8'), 'Original workspace');
  await assertNoMarker(path.join(profile, 'backend'));
  await assertNoMarker(path.join(profile, 'provider-credentials'));
  await assertNoMarker(path.join(profile, 'generation-profiles'));
  await assertNoMarker(path.join(profile, 'generation-attempts'));
  await launch();
  await page.getByRole('button', { name: setup.session.title, exact: true }).click();
  await page.getByRole('textbox', { name: 'Task description', exact: true }).waitFor();
  await until(mainFacts, (value) => value.observation?.runId === runId && !value.observation.stale
    && value.observation.status === 'cancelled', 'Original terminal snapshot after restart');
  const restored = await page.evaluate(() => window.devflowDesktop.getGenerationState());
  assert.equal(restored.ok, true); assert.equal(restored.value.attempts[0].status.run.id, runId);
  assert.equal((await mainFacts()).reads, 0); assert.equal((await mainFacts()).calls['generation:send-run'], undefined);
  assert.equal((await transport()).requests, 1);
  await page.screenshot({ path: path.join(output, question ? 'logical-question-source-reopened.png' : 'logical-send-source-reopened.png') });
  await close();
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({ baseline, scenario: question ? 'paused_question_exit' : 'held_sdk_exit', elapsedMs: Math.round(performance.now() - started), sourceElectron: true,
    installedArtifact: false, modelRequests: 1, credentialReads: 1, paid: false,
    verified: ['original_main_preload_renderer', 'original_python_cli_fd3_hmac', 'encrypted_fake_key', 'single_send_without_modal',
      'logical_snapshot_sse', ...(question ? ['actual_question_options_above_composer', 'paused_answer_no_resume', 'reload_original_answer',
        'native_exit_cancels_paused_question_without_resume'] : ['pause_continue_guidance_cancel', 'held_close_claim_and_window']),
      'unique_terminal', 'same_profile_restart'] }));
  }
} catch (error) {
  console.error('Original acceptance failure:', error);
  const diagnosticsRoot = path.join(repository, '.local', 'acceptance-diagnostics');
  await mkdir(diagnosticsRoot, { recursive: true });
  const diagnostics = await mkdtemp(path.join(diagnosticsRoot, 'logical-send-source-'));
  await writeFile(path.join(diagnostics, 'failure.log'), error.stack ?? String(error));
  console.error('Startup timing:', await readFile(path.join(directory, 'startup.json'), 'utf8').catch(() => 'unavailable'));
  if (repair) console.error('Repair transport:', await transport().catch(() => 'unavailable'));
  if (repair) console.error('Repair graph error:', await readFile(path.join(directory, 'repair-error.json'), 'utf8').catch(() => 'unavailable'));
  if (page && !page.isClosed()) {
    try {
      console.error('Backend status:', await page.evaluate(() => window.devflowDesktop.getBackendStatus()));
      console.error(await page.locator('body').innerText());
      console.error('Main facts:', await mainFacts());
      await page.screenshot({ path: path.join(diagnostics, 'failure.png') });
    } catch (diagnosticError) { console.error('Failure diagnostics:', diagnosticError); }
  }
  for (const file of ['startup.json', 'transport.json', 'repair-error.json']) {
    await cp(path.join(directory, file), path.join(diagnostics, file)).catch((copyError) => {
      if (copyError.code !== 'ENOENT') console.error('Could not save diagnostic file:', file, copyError);
    });
  }
  console.error('Saved diagnostics:', diagnostics);
  throw error;
} finally {
  if (application) {
    try {
      await writeFile(path.join(directory, 'release-close'), 'cleanup release');
      await close();
    } catch (shutdownError) {
      await application.close();
      console.error('Graceful fixture shutdown failed:', shutdownError);
    }
  }
  assert.equal(path.dirname(directory), fixtureRoot);
  assert.equal(path.dirname(await realpath(directory)), await realpath(fixtureRoot));
  assert.ok(path.basename(directory).startsWith('devflow-electron-send-'));
  try {
    if (keepFixture) {
      await rename(directory, retained);
      console.error('Retained source fixture:', retained);
    }
  } finally {
    await rm(directory, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
}
