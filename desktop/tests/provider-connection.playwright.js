async (page) => {
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  const base = new URL('/', page.url()).href;
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(() => {
    window.__providerProbe = { requests: [], saved: [], removed: [], pending: false };
    window.devflowDesktop = {
      getBackendStatus: async () => ({ phase: 'ready', health: null, capabilities: localStorage.getItem('provider-test-persistent') ? ['workbench.read'] : [], code: null, backendExit: null, shutdown: null }),
      listWorkspaces: async () => ({ ok: true, page: { items: [{ id: 'live-workspace', name: 'Live workspace', canonical_root: 'D:/fixture', created_at: '2026-12-07T00:00:00Z' }], next_cursor: null } }),
      listSessions: async () => ({ ok: true, page: { items: [{ id: 'live-session', workspace_id: 'live-workspace', title: 'Live session', created_at: '2026-12-07T00:00:00Z', archived_at: null, current_run: null }], next_cursor: null } }),
      prepareProviderConnection: async (request) => { window.__providerProbe.requests.push(request); return { ok: true, bindingId: 'test-binding' }; },
      testProviderConnection: async () => {
        const probe = window.__providerProbe;
        if (probe.pending) return new Promise((resolve) => { probe.resolve = resolve; });
        if (probe.failure) return { ok: false, code: probe.failure };
        const request = probe.requests.at(-1);
        const models = request.operation === 'test' ? [request.model] : ['coding-one', 'coding-two', 'vendor/coding-three'];
        return { ok: true, latencyMs: 24, modelCount: models.length, models };
      },
      cancelProviderConnection: async () => {},
      saveProviderCredential: async (request) => { window.__providerProbe.saved.push(request); return { ok: true, credentialRef: crypto.randomUUID() }; },
      removeProviderCredential: async (reference) => { window.__providerProbe.removed.push(reference); },
    };
  });
  await page.goto(base);
  await page.evaluate(() => localStorage.removeItem('devflow.workbench.v1'));
  await page.goto(`${base}#/settings/providers`);
  await page.reload();
  await page.getByRole('button', { name: '添加供应商', exact: true }).click();
  const catalog = await page.locator('#provider-type option').allTextContents();
  check(['Kimi (Moonshot)', '智谱 GLM', 'Google Gemini', '通义千问 (DashScope)'].every((name) => catalog.includes(name)), 'Requested providers missing');
  await page.getByLabel('供应商', { exact: true }).selectOption('kimi');
  check(await page.getByLabel('API 地址', { exact: true }).inputValue() === 'https://api.moonshot.cn/v1', 'Kimi endpoint missing');
  await page.getByLabel('API Key', { exact: true }).fill('fixture-user-key');
  check(await page.locator('#provider-key').getAttribute('type') === 'password', 'API key is visible by default');
  await page.getByRole('button', { name: '显示 API Key', exact: true }).click();
  check(await page.locator('#provider-key').getAttribute('type') === 'text', 'API key visibility toggle failed');
  await page.getByRole('button', { name: '隐藏 API Key', exact: true }).click();
  await page.getByRole('button', { name: '获取模型', exact: true }).click();
  await page.getByRole('status').filter({ hasText: '已获取 3 个模型' }).waitFor();
  await page.getByLabel('模型', { exact: true }).selectOption('coding-one');
  await page.getByLabel('模型', { exact: true }).selectOption('coding-two');
  await page.getByRole('button', { name: '测试连接', exact: true }).click();
  await page.getByRole('status').filter({ hasText: '连接成功' }).waitFor();
  check(await page.evaluate(() => window.__providerProbe.requests.at(-1).model === 'coding-two' && window.__providerProbe.requests.at(-1).operation === 'test'), 'Selected model was not tested');
  await page.screenshot({ path: 'output/playwright/provider-config-success.png', scale: 'css' });
  await page.getByRole('button', { name: '保存', exact: true }).click();
  await page.getByRole('dialog').waitFor({ state: 'hidden' });
  const saved = await page.evaluate(() => JSON.parse(localStorage.getItem('devflow.workbench.v1')).settings.providers[0]);
  check(saved.providerType === 'kimi' && saved.models.length === 2 && saved.credentialRef, 'Provider selection not persisted');
  check(!(await page.evaluate(() => localStorage.getItem('devflow.workbench.v1'))).includes('fixture-user-key'), 'API key leaked into localStorage');
  await page.getByRole('button', { name: '编辑 Kimi (Moonshot)', exact: true }).click();
  await page.locator('#provider-key').fill('fixture-rotated-key');
  await page.evaluate(() => {
    const original = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key === 'devflow.workbench.v1') throw new DOMException('Fixture quota failure', 'QuotaExceededError');
      return original.call(this, key, value);
    };
  });
  await page.getByRole('button', { name: '保存', exact: true }).click();
  await page.getByRole('dialog').waitFor({ state: 'hidden' });
  await page.getByRole('alert').filter({ hasText: '无法保存本地数据' }).waitFor();
  check(await page.evaluate((reference) => !window.__providerProbe.removed.includes(reference)
    && JSON.parse(localStorage.getItem('devflow.workbench.v1')).settings.providers[0].credentialRef === reference,
  saved.credentialRef), 'Failed metadata save retired the persisted credential');
  check(!(await page.evaluate(() => localStorage.getItem('devflow.workbench.v1'))).includes('fixture-rotated-key'), 'Rotated key leaked into metadata');
  await page.reload();
  await page.getByRole('button', { name: '编辑 Kimi (Moonshot)', exact: true }).click();
  check(await page.locator('#provider-key').inputValue() === '', 'Saved API key was returned to the form');
  await page.getByText('已加密保存', { exact: true }).waitFor();
  await page.getByRole('button', { name: '测试连接', exact: true }).click();
  await page.getByRole('status').filter({ hasText: '连接成功' }).waitFor();
  check(await page.evaluate(() => Boolean(window.__providerProbe.requests.at(-1).credentialRef) && !window.__providerProbe.requests.at(-1).apiKey), 'Saved key was not referenced');
  await page.evaluate(() => { window.__providerProbe.pending = true; });
  await page.getByRole('button', { name: '测试连接', exact: true }).click();
  await page.getByRole('button', { name: '正在测试…', exact: true }).waitFor();
  await page.locator('.provider-advanced > summary').click();
  await page.getByLabel('API 地址', { exact: true }).fill('https://api.example.com/v1');
  await page.evaluate(() => window.__providerProbe.resolve({ ok: true, latencyMs: 1, modelCount: 1, models: ['old-model'] }));
  check(await page.getByRole('status').filter({ hasText: '连接成功' }).count() === 0, 'Stale result leaked into changed config');
  check(await page.getByText('已加密保存', { exact: true }).count() === 0, 'Changed endpoint retained credential binding');
  await page.getByRole('button', { name: '取消', exact: true }).click();
  await page.evaluate(() => { window.__providerProbe.pending = false; window.__providerProbe.failure = 'auth'; });
  await page.getByRole('button', { name: '添加供应商', exact: true }).click();
  await page.getByLabel('供应商', { exact: true }).selectOption('glm');
  await page.getByLabel('API Key', { exact: true }).fill('fixture-glm-key');
  await page.getByLabel('手动添加模型', { exact: true }).fill('coding-one');
  await page.getByRole('button', { name: '添加模型', exact: true }).click();
  await page.getByRole('button', { name: '测试连接', exact: true }).click();
  await page.getByRole('alert').filter({ hasText: '鉴权失败' }).waitFor();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: '测试连接', exact: true }).scrollIntoViewIfNeeded();
  const bounds = await page.getByRole('dialog').boundingBox();
  check(bounds.x >= 0 && bounds.x + bounds.width <= 391, 'Narrow provider modal overflow');
  await page.screenshot({ path: 'output/playwright/provider-config-mobile.png', scale: 'css' });
  await page.getByRole('button', { name: '保存', exact: true }).click();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.evaluate(() => {
    const data = JSON.parse(localStorage.getItem('devflow.workbench.v1'));
    data.workspaces = [{ id: 'provider-test-workspace', name: 'Provider test', path: 'D:/fixture' }];
    data.conversations = [{ id: 'provider-test-chat', workspaceId: 'provider-test-workspace', title: 'Provider test', updatedAt: 1, archived: false, draft: '', messages: [] }];
    data.activeConversationId = 'provider-test-chat';
    localStorage.setItem('devflow.workbench.v1', JSON.stringify(data));
  });
  await page.goto(base);
  await page.reload();
  await page.getByRole('button', { name: '选择模型', exact: true }).click();
  await page.getByLabel('筛选供应商', { exact: true }).selectOption({ label: '智谱 GLM' });
  await page.getByRole('option', { name: 'coding-one', exact: true }).click();
  check((await page.getByRole('button', { name: '选择模型', exact: true }).innerText()).includes('智谱 GLM / coding-one'), 'Composer omits provider identity');
  await page.getByRole('button', { name: '选择模型', exact: true }).click();
  await page.getByLabel('筛选供应商', { exact: true }).selectOption({ label: 'Kimi (Moonshot)' });
  await page.getByRole('option', { name: 'coding-one', exact: true }).click();
  check((await page.getByRole('button', { name: '选择模型', exact: true }).innerText()).includes('Kimi (Moonshot) / coding-one'), 'Same-name model selected wrong provider');
  await page.reload();
  check((await page.getByRole('button', { name: '选择模型', exact: true }).innerText()).includes('Kimi (Moonshot) / coding-one'), 'Chat model selection not persisted');
  await page.getByRole('button', { name: '选择模型', exact: true }).click();
  await page.screenshot({ path: 'output/playwright/provider-model-selector.png', scale: 'css' });
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: '设置', exact: true }).click();
  await page.getByLabel('界面语言').selectOption('en');
  await page.getByRole('button', { name: '保存设置', exact: true }).click();
  await page.getByRole('navigation', { name: 'Settings categories' }).getByRole('button', { name: 'Providers', exact: true }).click();
  await page.getByRole('button', { name: 'Add provider', exact: true }).click();
  await page.getByLabel('Providers', { exact: true }).selectOption('gemini');
  await page.getByLabel('API Key', { exact: true }).fill('fixture-gemini-key');
  await page.getByRole('button', { name: 'Fetch models', exact: true }).click();
  await page.getByLabel('Model', { exact: true }).selectOption('coding-one');
  await page.getByRole('button', { name: 'Test connection', exact: true }).click();
  await page.getByRole('status').filter({ hasText: 'Connected' }).waitFor();
  check(await page.evaluate(() => window.__providerProbe.requests.at(-1).protocol === 'gemini'), 'Gemini uses wrong protocol');
  await page.screenshot({ path: 'output/playwright/provider-config-english.png', scale: 'css' });
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  await page.evaluate(() => localStorage.setItem('provider-test-persistent', '1'));
  await page.goto(base);
  await page.reload();
  await page.getByTestId('persistent-workbench').waitFor();
  await page.getByRole('button', { name: 'Live session', exact: true }).click();
  await page.getByRole('button', { name: 'Select model', exact: true }).click();
  await page.getByLabel('Filter providers', { exact: true }).selectOption({ label: '智谱 GLM' });
  await page.getByRole('option', { name: 'coding-one', exact: true }).click();
  check((await page.getByRole('button', { name: 'Select model', exact: true }).innerText()).includes('智谱 GLM / coding-one'), 'Persistent chat has no provider selector');
  await page.setViewportSize({ width: 640, height: 680 });
  await page.getByRole('button', { name: 'Close navigation', exact: true }).last().click();
  await page.getByRole('button', { name: 'Select model', exact: true }).click();
  await page.screenshot({ path: 'output/playwright/provider-persistent-selector.png', scale: 'css' });
  check(errors.length === 0, `Renderer errors: ${errors.join('; ')}`);
  return { catalog: catalog.length, encryptedReference: true, fetchSelectTestSave: true, staleResults: true, sameNameSelection: true, persistentSelector: true, i18n: true };
}
