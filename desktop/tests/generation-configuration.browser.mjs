import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { build, preview } from 'vite';
import { record } from './logical-profile-fixtures.mjs';
import { LogicalProfilesCodec } from '../dist/electron/main/backend/profilesCodec.js';

const require = createRequire(import.meta.url), codec = new LogicalProfilesCodec();
const desktop = fileURLToPath(new URL('../', import.meta.url));
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-model-config-'));
const output = path.resolve(desktop, '../output/playwright');
const workspace = { id: 'workspace_one', name: 'Original project', canonical_root: 'C:\\projects\\original', created_at: '2026-12-08T00:00:00Z' };
const sessions = ['one', 'two'].map((name) => ({ id: `session_${name}`, workspace_id: workspace.id, title: `Conversation ${name}`,
  created_at: workspace.created_at, archived_at: null, current_run: null }));
const vault = '15544ddc-c70a-4d56-914a-4fa975c917fb';
const provider = (type) => ({ id: `settings_${type}`, name: type, providerType: type, protocol: type === 'gemini' ? 'gemini' : 'openai-compatible',
  baseUrl: 'https://provider.example/v1', credentialEnv: '', credentialRef: vault, models: ['model_one'], enabled: true });
const fixture = { workspace, sessions, providers: ['deepseek', 'openai', 'gemini'].map(provider) };
const profiles = new Map(), mutations = [], calls = [], errors = [];
let loseRegister = false, rejectRegister = false, server, browser;
const proposal = (input) => ({ configId: `config_${input.providerConfigId}`, providerId: input.providerId, endpoint: input.endpoint,
  modelId: input.modelId, credential: input.credential, thinking: input.thinking, streaming: input.streaming });
const responseFor = (operation, value) => {
  calls.push({ operation, value });
  if (operation === 'history') return { profiles: [...profiles.values()], mutations, attempts: [] };
  if (operation === 'inspect') return { proposal: proposal(value), current: profiles.get(`config_${value.providerConfigId}`)?.record ?? null, selectionMode: 'current_on_prepare' };
  if (operation === 'resolve') {
    const mutation = mutations.find((item) => item.handle === value); assert.ok(mutation);
    mutation.outcome = 'observed'; mutation.code = null; return mutation;
  }
  assert.equal(operation, 'register');
  const previous = profiles.get(value.configId), version = previous ? previous.record.profile_version + 1 : 1;
  assert.equal(value.expectedVersion, previous?.record.profile_version ?? null);
  if (rejectRegister) {
    const mutation = { requestId: value.requestId, configId: value.configId, handle: `mutation_${mutations.length}`,
      outcome: 'rejected', code: 'DESKTOP_PROFILE_IN_USE' }; mutations.push(mutation); return mutation;
  }
  const item = record({ config_id: value.configId, version, provider: value.providerId });
  Object.assign(item.proposal, { model_id: value.modelId, endpoint: value.endpoint, thinking: value.thinking, streaming: value.streaming });
  item.provider_binding.endpoint = value.endpoint; item.model_profile.model_id = value.modelId;
  codec.validate('ProfileRecord', item);
  profiles.set(value.configId, { record: item, credential: value.credential });
  const mutation = { requestId: value.requestId, configId: value.configId, handle: `mutation_${mutations.length}`,
    outcome: loseRegister ? 'unknown' : 'observed', code: loseRegister ? 'GENERATION_CHANNEL_UNAVAILABLE' : null };
  mutations.push(mutation); return mutation;
};
try {
  await build({ root: desktop, build: { outDir: temporary, emptyOutDir: false,
    rollupOptions: { input: path.join(desktop, 'tests/ui/generation-configuration.html') } } });
  server = await preview({ root: desktop, build: { outDir: temporary }, preview: { host: '127.0.0.1', port: 0 }, plugins: [{
    name: 'generation-configuration-fixture', configurePreviewServer(instance) {
      instance.middlewares.use('/__fixture', (_request, response) => { response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify(fixture)); });
      instance.middlewares.use('/__configuration', async (request, response) => {
        try { const chunks = []; for await (const chunk of request) chunks.push(chunk);
          const { operation, value } = JSON.parse(Buffer.concat(chunks).toString());
          response.setHeader('Content-Type', 'application/json'); response.end(JSON.stringify({ ok: true, value: responseFor(operation, value) }));
        } catch (error) { errors.push(error.message); response.statusCode = 500; response.end('{}'); }
      });
    },
  }] });
  if (process.argv.includes('--serve')) {
    console.log(`Model configuration fixture: http://127.0.0.1:${server.httpServer.address().port}/tests/ui/generation-configuration.html`);
    await new Promise((resolve) => { process.once('SIGINT', resolve); process.once('SIGTERM', resolve); });
  } else {
    const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
    browser = await chromium.launch({ channel: process.env.DEVFLOW_BROWSER_CHANNEL || 'msedge', headless: true });
    const page = await browser.newPage({ viewport: { width: 1365, height: 1000 } });
    page.setDefaultTimeout(10_000); page.on('pageerror', (error) => errors.push(error.message));
    const url = `http://127.0.0.1:${server.httpServer.address().port}/tests/ui/generation-configuration.html`;
    const chooseSession = (name) => page.getByRole('button', { name: `Conversation ${name}`, exact: true }).click();
    const panel = page.getByRole('dialog', { name: 'Model configuration', exact: true });
    const open = () => page.getByRole('button', { name: 'Model configuration', exact: true }).click();
    const apply = () => panel.getByRole('button', { name: 'Apply model configuration', exact: true }).click();
    const count = () => calls.filter((item) => item.operation === 'register').length;
    const loops = page.getByRole('dialog', { name: 'Reasoning loop limit', exact: true });
    const openLoops = () => page.getByRole('button', { name: 'Reasoning loop limit', exact: true }).click();
    await page.goto(url); await chooseSession('one'); await open();
    assert.equal(await panel.getByLabel('Streaming output').isChecked(), true);
    assert.equal(await panel.getByLabel('DeepSeek thinking mode').isChecked(), false);
    assert.equal(count(), 0);
    await panel.getByLabel('Streaming output').uncheck(); await panel.getByLabel('DeepSeek thinking mode').check();
    await apply(); await panel.getByText('Model configuration registered', { exact: true }).waitFor();
    assert.equal(count(), 1);
    const original = calls.find((item) => item.operation === 'register').value;
    assert.deepEqual(original.credential, { kind: 'vault', reference: vault, protocol: 'openai-compatible', baseUrl: 'https://provider.example/v1' });
    assert.equal(original.thinking, true); assert.equal(original.streaming, false);
    await apply(); await panel.getByText('Model configuration registered', { exact: true }).waitFor(); assert.equal(count(), 1);
    const configuredCalls = calls.length;
    await page.keyboard.press('Escape'); await openLoops();
    assert.equal(await loops.getByLabel('Maximum loops', { exact: true }).inputValue(), '');
    assert.equal(await loops.getByRole('button', { name: 'Save', exact: true }).isDisabled(), true);
    const loopInput = loops.getByLabel('Maximum loops', { exact: true });
    for (const invalid of ['0', '-1', '1.5', '1e2', '9007199254740992']) {
      await loopInput.fill(invalid);
      assert.equal(await loops.getByRole('button', { name: 'Save', exact: true }).isDisabled(), true);
      await loops.getByRole('alert').waitFor();
    }
    await loopInput.fill('32'); await loops.getByRole('button', { name: 'Cancel', exact: true }).click();
    await openLoops(); assert.equal(await loopInput.inputValue(), '');
    for (const value of [1, Number.MAX_SAFE_INTEGER, 32]) {
      await loopInput.fill(String(value)); await loops.getByRole('button', { name: 'Save', exact: true }).click();
      await loops.waitFor({ state: 'hidden' });
      assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('devflow.workbench.v1')).settings.maxLoops), value);
      await openLoops(); assert.equal(await loopInput.inputValue(), String(value));
    }
    await page.keyboard.press('Escape'); await open();
    await panel.getByText('Model configuration registered', { exact: true }).waitFor();
    assert.equal(calls.length, configuredCalls, 'Changing only the loop limit must not replace or register the model selection');
    await mkdir(output, { recursive: true }); await page.screenshot({ path: path.join(output, 'model-configuration-desktop.png') });
    await page.reload(); await chooseSession('one'); await open();
    assert.equal(await panel.getByLabel('Streaming output').isChecked(), false);
    assert.equal(await panel.getByLabel('DeepSeek thinking mode').isChecked(), true);
    await page.keyboard.press('Escape'); await openLoops();
    assert.equal(await loopInput.inputValue(), '32');
    await loopInput.fill(''); await loops.getByRole('button', { name: 'Save', exact: true }).click();
    assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('devflow.workbench.v1')).settings.maxLoops), null);
    await openLoops(); await loopInput.fill('64'); await loopInput.press('Enter');
    await loops.waitFor({ state: 'hidden' });
    assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('devflow.workbench.v1')).settings.maxLoops), 64);
    await open();
    await apply(); await panel.getByText('Model configuration registered', { exact: true }).waitFor(); assert.equal(count(), 1);

    loseRegister = true; await panel.getByLabel('Streaming output').check(); await apply();
    await panel.getByRole('button', { name: 'Check original configuration receipt' }).waitFor(); assert.equal(count(), 2);
    const lost = structuredClone(mutations.at(-1));
    await page.reload(); await chooseSession('one'); await open(); await apply();
    await panel.getByRole('button', { name: 'Check original configuration receipt' }).click();
    await panel.getByText('Model configuration registered', { exact: true }).waitFor(); assert.equal(count(), 2);
    assert.equal(calls.findLast((item) => item.operation === 'resolve').value, lost.handle);
    loseRegister = false; rejectRegister = true; await panel.getByLabel('Streaming output').uncheck(); await apply();
    await panel.getByText('This model has an unfinished task', { exact: true }).waitFor(); assert.equal(count(), 3); rejectRegister = false;

    await page.evaluate(() => { window.generationConfigurationFixture.control.delay = true; });
    await apply(); await panel.getByText('Checking model configuration', { exact: true }).waitFor();
    await page.keyboard.press('Escape'); await page.getByRole('button', { name: 'Select model', exact: true }).click();
    await page.getByLabel('Filter providers').selectOption({ label: 'openai' });
    await page.getByRole('option', { name: 'model_one', exact: true }).click();
    await page.evaluate(() => { const control = window.generationConfigurationFixture.control; control.delay = false; control.release(); });
    await open(); await panel.getByRole('button', { name: 'Apply model configuration' }).waitFor();
    assert.equal(await panel.getByLabel('DeepSeek thinking mode').isDisabled(), true);
    await apply(); await panel.getByText('Model configuration registered', { exact: true }).waitFor(); assert.equal(count(), 4);
    assert.equal(calls.findLast((item) => item.operation === 'register').value.providerId, 'openai');
    assert.equal(calls.findLast((item) => item.operation === 'register').value.thinking, false);

    await panel.getByLabel('Streaming output').check();
    await page.evaluate(() => { window.generationConfigurationFixture.control.delayRegister = true; });
    await apply(); await panel.getByText('Checking model configuration', { exact: true }).waitFor();
    await page.waitForFunction(() => window.generationConfigurationFixture.control.registerHeld);
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Settings', exact: true }).click();
    await page.getByRole('button', { name: 'Back to workspace', exact: true }).waitFor();
    await page.evaluate(() => { const control = window.generationConfigurationFixture.control; control.delayRegister = false; control.release(); });
    await page.getByRole('button', { name: 'Back to workspace', exact: true }).click(); await open();
    await panel.getByText('Model configuration not registered', { exact: true }).waitFor();
    await apply(); await panel.getByText('Model configuration registered', { exact: true }).waitFor(); assert.equal(count(), 5);

    await page.keyboard.press('Escape'); await chooseSession('two'); await open();
    await apply(); await panel.getByText('Model configuration registered', { exact: true }).waitFor(); assert.equal(count(), 5);
    await page.keyboard.press('Escape'); await openLoops(); await loopInput.fill('99');
    await chooseSession('one'); await loops.waitFor({ state: 'hidden' }); await openLoops();
    assert.equal(await loopInput.inputValue(), '64'); await page.keyboard.press('Escape'); await open();
    await page.evaluate(() => { window.generationConfigurationFixture.control.available = false; });
    await panel.waitFor({ state: 'hidden' }); await open();
    await panel.getByText('Model configuration service unavailable', { exact: true }).waitFor();
    assert.equal(await panel.getByRole('button', { name: 'Apply model configuration' }).isDisabled(), true);
    await page.evaluate(() => { window.generationConfigurationFixture.control.available = true; });
    await panel.waitFor({ state: 'hidden' }); await page.getByRole('button', { name: 'Select model', exact: true }).click();
    await page.getByLabel('Filter providers').selectOption({ label: 'gemini' }); await page.getByRole('option', { name: 'model_one', exact: true }).click();
    await open(); await panel.getByText('Task execution is unavailable for this provider', { exact: true }).waitFor();
    assert.equal(await panel.getByRole('button', { name: 'Apply model configuration' }).isDisabled(), true); assert.equal(count(), 5);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('.wb-mobile-sidebar-close').count(), 0);
    await open();
    await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
    const box = await panel.boundingBox(); assert.ok(box.x >= 0 && box.y >= 0 && box.x + box.width <= 390 && box.y + box.height <= 844);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.screenshot({ path: path.join(output, 'model-configuration-dark-mobile.png') });
    await page.keyboard.press('Escape'); await openLoops(); await loopInput.fill('9007199254740991');
    const loopBox = await loops.boundingBox(); assert.ok(loopBox.x >= 0 && loopBox.y >= 0 && loopBox.x + loopBox.width <= 390 && loopBox.y + loopBox.height <= 844);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await page.screenshot({ path: path.join(output, 'run-limit-dark-mobile.png') });
    await page.keyboard.press('Escape'); await page.setViewportSize({ width: 1365, height: 1000 });
    await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
    await openLoops(); await page.screenshot({ path: path.join(output, 'run-limit-desktop.png') });
    await page.keyboard.press('Escape');
    assert.equal(await page.getByRole('button', { name: 'Send', exact: true }).isDisabled(), true);
    const forbiddenCalls = await page.evaluate(() => window.generationConfigurationFixture.calls.filter((item) =>
      ['send', 'prepare', 'confirm', 'revoke-run', 'revoke-profile', 'credential', 'probe'].includes(item.operation)));
    assert.deepEqual(forbiddenCalls, []); assert.deepEqual(errors, []);
    const originalSettings = await page.evaluate(() => localStorage.getItem('devflow.workbench.v1'));
    for (const invalid of [0, -1, 1.5, Number.MAX_SAFE_INTEGER + 1, '3', true, {}]) {
      const corrupted = JSON.parse(originalSettings); corrupted.settings.maxLoops = invalid;
      const exact = JSON.stringify(corrupted);
      await page.evaluate((value) => localStorage.setItem('devflow.workbench.v1', value), exact);
      await page.reload(); await page.getByTestId('persistent-workbench').waitFor();
      await page.getByRole('alert').filter({ hasText: /Saved chats could not be read|本地会话数据/ }).waitFor();
      assert.equal(await page.evaluate(() => localStorage.getItem('devflow.workbench.v1')), exact);
    }
    assert.deepEqual(errors, []);
    console.log('Model configuration and loop preference passed: original vault/options/CAS, strict nullable integer/persistence, cancellation/session boundaries, no profile mutation for limits, corrupt storage preserved, desktop/mobile layouts and no Run or credential action.');
  }
} finally {
  await browser?.close();
  if (server) await new Promise((resolve) => server.httpServer.close(resolve));
  await rm(temporary, { recursive: true, force: true });
}
