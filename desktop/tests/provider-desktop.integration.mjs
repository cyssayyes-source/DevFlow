import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { readFile, readdir, writeFile, mkdir } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { join, resolve } from 'node:path';

export async function verifyProviderDesktop(electronLauncher) {
  const root = fileURLToPath(new URL('../../', import.meta.url));
  const profile = resolve(root, 'output/playwright', `providers-desktop-${Date.now()}`);
  const requests = [];
  const server = createServer(async (request, response) => {
    let body = '';
    for await (const chunk of request) body += chunk;
    requests.push({ url: request.url, method: request.method, headers: request.headers, body: body ? JSON.parse(body) : null });
    response.setHeader('Content-Type', 'application/json');
    if (request.headers.authorization !== 'Bearer fixture-desktop-key') { response.writeHead(401); response.end('{"error":"fixture denied"}'); return; }
    response.end(JSON.stringify(request.method === 'GET' ? { data: [{ id: 'fixture-model' }] }
      : { choices: [{ message: { role: 'assistant', content: 'ok' } }] }));
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const endpoint = `http://127.0.0.1:${server.address().port}/v1`;
  let application;
  try {
    application = await electronLauncher.launch({
      executablePath: join(root, 'desktop/node_modules/electron/dist/electron.exe'),
      args: [join(root, 'desktop'), `--user-data-dir=${profile}`], cwd: join(root, 'desktop'), timeout: 15000,
    });
    const actualProfile = await application.evaluate(({ app }) => app.getPath('userData'));
    assert.equal(resolve(actualProfile), profile, 'Integration test must not use the real desktop profile');
    let page = await application.firstWindow();
    page.setDefaultTimeout(5000);
    await page.getByRole('button', { name: '设置', exact: true }).waitFor({ timeout: 15000 });
    await page.getByRole('button', { name: '设置', exact: true }).click();
    await page.getByRole('navigation', { name: '设置分类' }).getByRole('button', { name: '供应商', exact: true }).click();
    await page.getByRole('button', { name: '添加供应商', exact: true }).click();
    await page.getByLabel('供应商', { exact: true }).selectOption('openai-compatible');
    await page.getByLabel('供应商名称', { exact: true }).fill('Local fixture');
    await page.getByLabel('API 地址', { exact: true }).fill(endpoint);
    await page.getByLabel('API Key', { exact: true }).fill('fixture-desktop-key');
    await page.getByRole('button', { name: '获取模型', exact: true }).click();
    await page.getByRole('status').filter({ hasText: '已获取 1 个模型' }).waitFor();
    await page.getByLabel('模型', { exact: true }).selectOption('fixture-model');
    await page.getByRole('button', { name: '测试连接', exact: true }).click();
    await page.getByRole('status').filter({ hasText: '连接成功' }).waitFor();
    await page.getByRole('button', { name: '保存', exact: true }).click();
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    const storage = await page.evaluate(() => localStorage.getItem('devflow.workbench.v1'));
    assert.ok(!storage.includes('fixture-desktop-key'));
    const provider = JSON.parse(storage).settings.providers[0];
    assert.ok(provider.credentialRef);
    const directory = join(profile, 'provider-credentials');
    const files = await readdir(directory);
    assert.equal(files.length, 1);
    assert.equal(files[0], `${provider.credentialRef}.bin`);
    assert.ok(!(await readFile(join(directory, files[0]))).includes(Buffer.from('fixture-desktop-key')));
    await application.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); });
    await application.close();
    application = await electronLauncher.launch({
      executablePath: join(root, 'desktop/node_modules/electron/dist/electron.exe'),
      args: [join(root, 'desktop'), `--user-data-dir=${profile}`], cwd: join(root, 'desktop'), timeout: 15000,
    });
    assert.equal(resolve(await application.evaluate(({ app }) => app.getPath('userData'))), profile);
    page = await application.firstWindow();
    page.setDefaultTimeout(5000);
    await page.getByRole('button', { name: '设置', exact: true }).waitFor({ timeout: 15000 });
    await page.getByRole('button', { name: '设置', exact: true }).click();
    await page.getByRole('navigation', { name: '设置分类' }).getByRole('button', { name: '供应商', exact: true }).click();
    const restored = JSON.parse(await page.evaluate(() => localStorage.getItem('devflow.workbench.v1'))).settings.providers[0];
    assert.equal(restored.credentialRef, provider.credentialRef);
    assert.equal(restored.providerType, 'openai-compatible');
    await page.getByRole('button', { name: '编辑 Local fixture', exact: true }).click();
    assert.equal(await page.locator('#provider-key').inputValue(), '');
    await page.getByRole('button', { name: '测试连接', exact: true }).click();
    await page.getByRole('status').filter({ hasText: '连接成功' }).waitFor();
    const screenshot = await application.evaluate(async ({ BrowserWindow }) => {
      const window = BrowserWindow.getAllWindows()[0];
      const [width, height] = window.getContentSize();
      return (await window.capturePage()).resize({ width, height }).toPNG();
    });
    await mkdir(join(root, 'output/playwright'), { recursive: true });
    await writeFile(join(root, 'output/playwright/provider-desktop-verified.png'), screenshot);
    assert.deepEqual(requests.map((request) => `${request.method} ${request.url}`), ['GET /v1/models', 'POST /v1/chat/completions', 'POST /v1/chat/completions']);
    assert.ok(requests.slice(1).every((request) => request.body.model === 'fixture-model' && request.body.max_tokens === 16));
    await page.getByRole('button', { name: '取消', exact: true }).click();
    await page.getByRole('button', { name: '删除 Local fixture', exact: true }).click();
    await page.getByRole('button', { name: '删除', exact: true }).click();
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    for (let attempt = 0; attempt < 20 && (await readdir(directory)).length; attempt++) await new Promise((done) => setTimeout(done, 25));
    assert.equal((await readdir(directory)).length, 0);
    return { encryptedPersistence: true, restoredCredentialTest: true, selectedModelRequest: true, credentialDeletion: true };
  } finally {
    if (application) {
      await application.evaluate(({ dialog }) => { dialog.showMessageBox = async () => ({ response: 1, checkboxChecked: false }); });
      await application.close();
    }
    server.closeAllConnections();
    await new Promise((done) => server.close(done));
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const require = createRequire(import.meta.url);
  const { _electron } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
  console.log(JSON.stringify(await verifyProviderDesktop(_electron)));
}
