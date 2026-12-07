import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { execFile } from 'node:child_process';
import { mkdtemp, mkdir, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const require = createRequire(import.meta.url);
const execute = promisify(execFile);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const applicationDirectory = process.env.DEVFLOW_TEST_APPLICATION ?? desktop;
const installation = path.join(applicationDirectory, '.backend-runtime');
const profile = await mkdtemp(path.join(tmpdir(), 'devflow-workbench-artifacts-'));
const output = path.resolve(desktop, '../output/playwright');
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_RENDERER_URL;
const errors = [];
let application;
let page;
const seed = async (...args) => JSON.parse((await execute(path.join(installation, 'python/python.exe'), ['-I',
  path.join(desktop, 'tests/run-observation-seed.py'), path.join(installation, 'application'), path.join(profile, 'backend'), ...args],
{ encoding: 'utf8', windowsHide: true, timeout: 30_000 })).stdout);

async function launch() {
  application = await electron.launch({ executablePath: require('electron'), args: [applicationDirectory, `--user-data-dir=${profile}`], cwd: desktop, env, timeout: 30_000 });
  page = await application.firstWindow();
  page.setDefaultTimeout(15_000);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.waitForFunction(async () => (await window.devflowDesktop?.getBackendStatus())?.phase === 'ready', undefined, { timeout: 30_000 });
  await page.getByTestId('persistent-workbench').waitFor();
  await application.evaluate(({ dialog, BrowserWindow }) => {
    dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false });
    BrowserWindow.getAllWindows()[0].setContentSize(1365, 900);
  });
  // Observe actual decoded HTTP metadata without replacing responses or authentication.
  await application.evaluate((_electron, module) => {
    const { BackendHttpTransport } = process.getBuiltinModule('module').createRequire(module)(module);
    const request = BackendHttpTransport.prototype.request;
    const state = globalThis.artifactConsumer = { pages: [] };
    BackendHttpTransport.prototype.request = async function(input, options) {
      const response = await request.call(this, input, options);
      if (input.operation === 'listArtifacts') {
        state.pages.push({ runId: input.id, page: structuredClone(response.body) });
      }
      return response;
    };
  }, path.join(applicationDirectory, 'dist/electron/main/backend/httpTransport.js'));
}

async function close() {
  await application.close();
  application = undefined;
}

async function select(selection) {
  if (!await page.locator(`[data-session-id="${selection.sessionId}"]`).isVisible()) {
    await page.getByRole('button', { name: '\u5207\u6362\u4fa7\u680f', exact: true }).click();
  }
  await page.locator(`[data-session-id="${selection.sessionId}"]`).click();
  await page.waitForFunction((id) => document.querySelector('.run-facts-identity code')?.textContent === id, selection.runId);
  await page.getByRole('tab', { name: '\u4ea7\u7269', exact: true }).click();
}

const pagination = () => page.locator('.run-facts-pagination');
const records = () => page.locator('.run-fact-item');
const title = (name) => page.locator('.run-fact-item header strong').filter({ hasText: name });
const nextPage = () => pagination().getByRole('button', { name: '\u4e0b\u4e00\u9875', exact: true }).click();

try {
  const original = await seed();
  const projection = await seed('projection', original.runId);
  const extras = await seed('artifacts', original.runId, '50');
  const related = await seed('related', original.runId);
  const foreign = await seed('projection', related.runId);
  assert.equal(createHash('sha256').update(projection.text).digest('hex'), projection.projectionHash);
  assert.equal(Buffer.byteLength(projection.text), projection.projectionSize);
  await launch();
  const status = await page.evaluate(() => window.devflowDesktop.getBackendStatus());
  assert.ok(status.capabilities.includes('artifacts.read'));
  for (const capability of ['validation.read', 'run.control', 'run.create']) assert.ok(!status.capabilities.includes(capability));
  await select(original);
  await title('message_display').waitFor();
  assert.equal(await records().count(), 50);
  assert.equal(await page.locator('.projection-content').count(), 0);
  const first = await application.evaluate(() => globalThis.artifactConsumer.pages[0].page);
  assert.equal(first.items.length, 50);
  assert.ok(first.next_cursor);
  assert.deepEqual(first.items[0], { id: projection.projectionId, run_id: original.runId, kind: 'message_display',
    content_hash: projection.projectionHash, size: projection.projectionSize, created_at: '2026-12-06T00:00:00Z',
    classification: 'redacted_projection', source_artifact_id: projection.rawId, projection_rule_version: projection.rule });
  assert.deepEqual(first.items.slice(1), extras.items.slice(0, 49));
  await records().first().locator('summary').click();
  await page.getByText(projection.rawId, { exact: true }).waitFor();
  await records().first().getByRole('button', { name: '\u67e5\u770b\u6b63\u6587', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('.projection-text')?.textContent?.endsWith('\u{1f600}'));
  const firstText = await page.locator('.projection-text').textContent();
  assert.equal([...firstText].length, 16_384);
  await page.locator('.projection-content').getByRole('button', { name: '\u4e0b\u4e00\u9875', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('.projection-text')?.textContent?.startsWith('<img'));
  assert.equal(firstText + await page.locator('.projection-text').textContent(), projection.text);
  assert.equal(await page.evaluate(() => window.injected), undefined);
  assert.ok(!(await page.locator('body').innerText()).includes('private-message-fixture-not-for-renderer'));
  for (const [artifact_id, sha256] of [[extras.rawId, extras.rawHash], [extras.unregisteredId, extras.unregisteredHash],
    [foreign.projectionId, foreign.projectionHash], [projection.projectionId, '0'.repeat(64)]]) {
    const result = await page.evaluate((request) => window.devflowDesktop.readProjection(request),
      { run_id: original.runId, artifact_id, sha256, offset: 0, limit: 100 });
    assert.equal(result.ok, false);
    assert.equal(Object.hasOwn(result, 'page'), false);
  }
  await mkdir(output, { recursive: true });
  await page.screenshot({ path: path.join(output, 'workbench-artifacts-installed-desktop.png') });
  await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setContentSize(640, 800));
  if (await page.locator('.wb-mobile-sidebar-close').isVisible()) await page.locator('.wb-mobile-sidebar-close').click();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: path.join(output, 'workbench-artifacts-installed-narrow.png') });
  await application.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].setContentSize(1365, 900));
  await nextPage();
  await title('consumer_projection_049').waitFor();
  assert.equal(await records().count(), 1);
  assert.equal(await page.locator('.projection-content').count(), 0);
  const second = await application.evaluate(() => globalThis.artifactConsumer.pages[1].page);
  assert.deepEqual(second, { items: extras.items.slice(49), next_cursor: null });
  const listedIds = [...first.items, ...second.items].map((item) => item.id);
  for (const absent of [projection.rawId, extras.rawId, extras.unregisteredId, foreign.projectionId]) assert.ok(!listedIds.includes(absent));
  await select(related);
  await title('message_display').waitFor();
  assert.equal(await records().count(), 1);
  assert.equal(await title('consumer_projection_049').count(), 0);
  const otherPage = await application.evaluate(() => globalThis.artifactConsumer.pages.at(-1));
  assert.equal(otherPage.runId, related.runId);
  assert.deepEqual(otherPage.page.items.map((item) => item.id), [foreign.projectionId]);
  await close();

  await launch();
  await select(original);
  await title('message_display').waitFor();
  const restarted = await application.evaluate(() => globalThis.artifactConsumer.pages[0].page);
  assert.deepEqual(restarted.items, first.items);
  await records().first().getByRole('button', { name: '\u67e5\u770b\u6b63\u6587', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('.projection-text')?.textContent?.endsWith('\u{1f600}'));
  assert.equal(await page.locator('.projection-text').textContent(), firstText);
  assert.deepEqual(errors, []);
  await close();
  const build = JSON.parse(await readFile(path.join(installation, 'build.json'), 'utf8'));
  console.log(JSON.stringify({ verified: ['installed_artifacts_capability', 'registered_projection_metadata',
    'bounded_50_plus_1_pages', 'raw_unregistered_foreign_excluded', 'hash_size_rule_bound_content',
    'escaped_unicode_content', 'raw_unregistered_foreign_wrong_hash_read_refusal',
    'selected_run_artifacts_only', 'registered_artifacts_survive_shutdown_restart', 'desktop_narrow_layout'], build }));
} catch (error) {
  await mkdir(output, { recursive: true });
  await page?.screenshot({ path: path.join(output, 'workbench-artifacts-installed-failure.png') }).catch(() => undefined);
  throw error;
} finally {
  if (application) await close();
  assert.equal(path.dirname(profile), path.resolve(tmpdir()));
  assert.ok(path.basename(profile).startsWith('devflow-workbench-artifacts-'));
  await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
