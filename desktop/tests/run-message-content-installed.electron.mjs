import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtemp, rm } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ProjectionContentModel } from '../src/renderer/features/workbench/projectionContentModel.ts';

const require = createRequire(import.meta.url);
const { _electron: electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const profile = await mkdtemp(path.join(tmpdir(), 'devflow-message-content-'));
const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.DEVFLOW_RENDERER_URL;
const seed = (...args) => JSON.parse(execFileSync(path.join(desktop, '.backend-runtime/python/python.exe'), ['-I',
  path.join(desktop, 'tests/run-observation-seed.py'), path.join(desktop, '.backend-runtime/application'), path.join(profile, 'backend'), ...args],
{ encoding: 'utf8', windowsHide: true, timeout: 30_000 }));
let application;
try {
  const selection = seed();
  const fixture = seed('projection', selection.runId);
  application = await electron.launch({ executablePath: require('electron'), args: [desktop, `--user-data-dir=${profile}`], cwd: desktop, env });
  const page = await application.firstWindow();
  const deadline = Date.now() + 30_000;
  for (;;) {
    const state = await page.evaluate(() => window.devflowDesktop?.getBackendStatus());
    if (state?.phase === 'ready') break;
    assert.ok(Date.now() < deadline, `Backend readiness deadline: ${JSON.stringify(state)}`);
    await page.waitForTimeout(100);
  }
  await page.evaluate((value) => {
    window.observations = [];
    window.stopObservation = window.devflowDesktop.observeRun(value, (event) => window.observations.push(event));
  }, selection);
  await page.waitForFunction((id) => window.observations.some((event) => event.kind === 'state'
    && event.state.snapshot?.messages.items.some((message) => message.id === id)), fixture.messageId);
  const message = await page.evaluate((id) => window.observations.at(-1).state.snapshot.messages.items.find((value) => value.id === id), fixture.messageId);
  assert.equal(message.content, undefined);
  assert.equal(message.run_id, selection.runId);
  assert.equal(message.content_offset, [...fixture.text].length);
  assert.equal(message.content_hash, createHash('sha256').update(fixture.text).digest('hex'));
  const reference = { artifact_id: message.content_ref, sha256: message.content_hash,
    classification: 'redacted_projection', total_code_points: message.content_offset };
  const bridge = { readProjection: (request) => page.evaluate((value) => window.devflowDesktop.readProjection(value), request) };
  const model = new ProjectionContentModel(bridge, message.run_id, reference);
  await model.load();
  assert.equal(model.snapshot().phase, 'ready');
  const first = model.snapshot().page;
  assert.equal(first.next_offset, 16384);
  assert.equal([...first.text].at(-1), '\u{1f600}');
  await model.load(first.next_offset);
  assert.equal(model.snapshot().phase, 'ready');
  const last = model.snapshot().page;
  assert.equal(last.next_offset, null);
  assert.equal(first.text + last.text, fixture.text);
  assert.equal(await page.evaluate(() => window.injected), undefined);
  const mismatch = new ProjectionContentModel(bridge, message.run_id, { ...reference, total_code_points: message.content_offset + 1 });
  await mismatch.load();
  assert.equal(mismatch.snapshot().code, 'PROJECTION_CONTENT_CHANGED');
  for (const change of [{ run_id: 'run_foreign' }, { sha256: '0'.repeat(64) },
    { artifact_id: fixture.rawId, sha256: fixture.rawHash }, { path: 'C:/private' }]) {
    const result = await bridge.readProjection({ run_id: message.run_id, artifact_id: reference.artifact_id,
      sha256: reference.sha256, offset: 0, limit: 16384, ...change });
    assert.equal(result.ok, false);
    assert.equal(Object.hasOwn(result, 'page'), false);
    assert.ok(!JSON.stringify(result).includes('private-message-fixture'));
  }
  model.cancel();
  await page.reload();
  await page.waitForFunction(() => Boolean(window.devflowDesktop?.readProjection));
  await model.load();
  assert.equal(model.snapshot().phase, 'ready');
  console.log('Installed Electron message content passed: real observed message reference, two authenticated Unicode pages, original digest/length binding, raw/foreign/hash/path rejection and reload.');
} finally {
  if (application) {
    await application.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); });
    await application.close();
  }
  assert.equal(path.dirname(profile), path.resolve(tmpdir()));
  assert.ok(path.basename(profile).startsWith('devflow-message-content-'));
  await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
