async (page) => {
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const base = new URL('/', page.url()).href;
  await page.goto(base);
  await page.evaluate(() => localStorage.removeItem('devflow.workbench.v1'));
  await page.goto(`${base}#/settings/providers`);
  await page.getByRole('button', { name: '添加供应商', exact: true }).click();
  await page.getByRole('button', { name: '测试连接', exact: true }).click();
  await page.getByRole('alert').filter({ hasText: '请在 DevFlow 桌面版中测试供应商连接。' }).waitFor();
  await page.getByRole('button', { name: '取消', exact: true }).click();
  await page.evaluate(() => {
    window.__connectionRequests = [];
    window.__connectionDrafts = [];
    window.__cancelCount = 0;
    window.devflowDesktop = {
      selectWorkspaceDirectory: async () => null,
      prepareProviderConnection: async (request) => {
        window.__connectionDrafts.push(request);
        return { ok: true, bindingId: `binding-${window.__connectionDrafts.length}` };
      },
      testProviderConnection: (bindingId) => new Promise((resolve) => window.__connectionRequests.push({ bindingId, resolve })),
      cancelProviderConnection: async () => { window.__cancelCount++; },
    };
  });
  const resolve = async (result) => page.evaluate((value) => window.__connectionRequests.at(-1).resolve(value), result);
  await page.getByRole('button', { name: '添加供应商', exact: true }).click();
  await page.getByLabel('供应商模板', { exact: true }).selectOption('openai');
  await page.getByRole('button', { name: '测试连接', exact: true }).click();
  check(await page.getByRole('button', { name: '正在测试…', exact: true }).isDisabled(), 'Pending button is not disabled');
  check(await page.evaluate(() => {
    const request = window.__connectionDrafts.at(-1);
    return request.protocol === 'openai-compatible' && request.baseUrl === 'https://api.openai.com/v1' && request.credentialEnv === 'OPENAI_API_KEY' && Object.keys(request).length === 3
      && window.__connectionRequests.at(-1).bindingId === 'binding-1';
  }), 'Bridge must prepare a draft and test only its binding ID');
  await resolve({ ok: true, latencyMs: 42, modelCount: 3 });
  await page.getByRole('status').filter({ hasText: '连接成功 · 42 ms · 3 个模型' }).waitFor();
  check(await page.getByLabel('模型列表（每行一个）').inputValue() === '', 'Testing mutated configured models');
  await page.screenshot({ path: 'output/playwright/provider-connection-success.png' });
  await page.getByRole('button', { name: '测试连接', exact: true }).click();
  await resolve({ ok: false, code: 'auth', status: 401 });
  await page.getByRole('alert').filter({ hasText: '鉴权失败，请检查凭据是否正确。' }).waitFor();
  await page.getByRole('button', { name: '测试连接', exact: true }).click();
  await page.getByLabel('API 地址', { exact: true }).fill('http://localhost:1234/v1');
  await resolve({ ok: true, latencyMs: 1, modelCount: 99 });
  check(await page.getByRole('status').filter({ hasText: '连接成功' }).count() === 0, 'Stale response appeared for changed configuration');
  check(await page.getByRole('button', { name: '测试连接', exact: true }).isEnabled(), 'Changed configuration is stuck pending');
  await page.getByRole('button', { name: '测试连接', exact: true }).click();
  await resolve({ ok: false, code: 'missing_credential' });
  await page.getByRole('alert').filter({ hasText: '未找到环境变量 OPENAI_API_KEY' }).waitFor();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: '测试连接', exact: true }).scrollIntoViewIfNeeded();
  const bounds = await page.getByRole('dialog').boundingBox();
  check(bounds.x >= 0 && bounds.x + bounds.width <= 391, 'Provider editor overflows narrow viewport');
  await page.screenshot({ path: 'output/playwright/provider-connection-mobile.png' });
  await page.getByRole('button', { name: '测试连接', exact: true }).click();
  const cancelledBefore = await page.evaluate(() => window.__cancelCount);
  await page.getByRole('button', { name: '取消', exact: true }).click();
  check(await page.evaluate(() => window.__cancelCount) > cancelledBefore, 'Closing editor did not cancel pending request');
  await resolve({ ok: true, latencyMs: 10, modelCount: 1 });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.getByRole('navigation', { name: '设置分类' }).getByRole('button', { name: '通用', exact: true }).click();
  await page.getByLabel('界面语言').selectOption('en');
  await page.getByRole('button', { name: '保存设置', exact: true }).click();
  await page.getByRole('navigation', { name: 'Settings categories' }).getByRole('button', { name: 'Providers', exact: true }).click();
  await page.getByRole('button', { name: 'Add provider', exact: true }).click();
  await page.getByRole('button', { name: 'Test connection', exact: true }).click();
  await resolve({ ok: true, latencyMs: 20, modelCount: 1 });
  await page.getByRole('status').filter({ hasText: 'Connected · 20 ms · 1 model' }).waitFor();
  await page.screenshot({ path: 'output/playwright/provider-connection-english.png' });
  check(errors.length === 0, `Renderer errors: ${errors.join('; ')}`);
  console.log('Provider UI: browser fallback, pending, success, retry, failure, stale response, cancellation, narrow viewport and English passed.');
}
