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
const profile = await mkdtemp(path.join(tmpdir(), 'devflow-projection-electron-'));
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_RENDERER_URL;
let application;
try {
  const seed = JSON.parse(execFileSync(path.join(desktop, '.backend-runtime/python/python.exe'), ['-I',
    path.join(desktop, 'tests/projection-content-seed.py'), path.join(desktop, '.backend-runtime/application'), path.join(profile, 'backend')],
  { encoding: 'utf8', windowsHide: true, timeout: 30_000 }));
  application = await electron.launch({ executablePath: require('electron'), args: [desktop, `--user-data-dir=${profile}`], cwd: desktop, env });
  const page = await application.firstWindow();
  const deadline = Date.now() + 30_000;
  for (;;) {
    const state = await page.evaluate(() => window.devflowDesktop?.getBackendStatus());
    if (state?.phase === 'ready') break;
    assert.ok(Date.now() < deadline, `Backend readiness deadline: ${JSON.stringify(state)}`);
    await page.waitForTimeout(100);
  }
  const request = { run_id: 'run_one', artifact_id: seed.reference.artifact_id, sha256: seed.reference.sha256, offset: 0, limit: 16384 };
  const first = await page.evaluate((value) => window.devflowDesktop.readProjection(value), request);
  assert.equal(first.ok, true, JSON.stringify(first));
  assert.equal(first.page.text, [...seed.text].slice(0, 16384).join(''));
  assert.equal(first.page.next_offset, 16384);
  const second = await page.evaluate((value) => window.devflowDesktop.readProjection(value), { ...request, offset: first.page.next_offset });
  assert.equal(second.ok, true);
  assert.equal(first.page.text + second.page.text, seed.text);
  assert.equal(second.page.next_offset, null);
  for (const changes of [{ run_id: 'run_two' }, { sha256: '0'.repeat(64) },
    { artifact_id: seed.raw.artifact_id, sha256: seed.raw.sha256 }, { path: 'C:/secret' }]) {
    const denied = await page.evaluate((value) => window.devflowDesktop.readProjection(value), { ...request, ...changes });
    assert.equal(denied.ok, false);
    assert.ok(!JSON.stringify(denied).includes('private-raw'));
    assert.equal(Object.hasOwn(denied, 'page'), false);
  }
  await page.reload();
  await page.waitForFunction(() => Boolean(window.devflowDesktop?.readProjection));
  assert.equal((await page.evaluate((value) => window.devflowDesktop.readProjection(value), request)).ok, true);
  await application.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); });
  await application.close();
  application = undefined;
  console.log('Real Electron projection passed: installed storage, registered redacted bytes, astral code-point pages, raw/foreign/hash/path rejection, reload and managed exit.');
} finally {
  await application?.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); }).catch(() => undefined);
  await application?.close();
  assert.equal(path.dirname(profile), path.resolve(tmpdir()));
  assert.ok(path.basename(profile).startsWith('devflow-projection-electron-'));
  await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
