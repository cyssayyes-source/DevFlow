async (page) => {
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const base = new URL('/', page.url()).href;
  await page.goto(base);
  await page.evaluate(async () => {
    const { initialData } = await import('/src/renderer/features/workbench/fixtures.ts');
    localStorage.setItem('devflow.workbench.v1', JSON.stringify(initialData));
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.reload();
  const persisted = async (predicate) => {
    await page.waitForFunction((source) => {
      const data = JSON.parse(localStorage.getItem('devflow.workbench.v1') || 'null');
      return data && new Function('settings', `return (${source})(settings)`)(data.settings);
    }, predicate.toString());
  };
  const section = async (name) => page.getByRole('navigation', { name: '设置分类' }).getByRole('button', { name, exact: true }).click();
  const back = async () => page.getByRole('button', { name: '返回工作台' }).click();
  const permissions = page.getByRole('button', { name: '权限预设', exact: true });
  await permissions.click();
  check(await page.getByRole('menuitemradio').count() === 3, 'Expected three permission presets');
  check(await page.getByRole('menuitemradio', { name: '请求审批' }).getAttribute('aria-checked') === 'true', 'Default permission is not ask');
  await page.screenshot({ path: 'output/playwright/settings-permissions.png' });
  await page.getByRole('menuitemradio', { name: '默认拒绝' }).click();
  await persisted((settings) => settings.permission === 'deny');
  await permissions.focus();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('End');
  await page.keyboard.press('Enter');
  await persisted((settings) => settings.permission === 'allow');
  check(await permissions.getAttribute('aria-expanded') === 'false', 'Permission menu stayed open');
  await permissions.click();
  await page.keyboard.press('Escape');
  check(await permissions.evaluate((element) => element === document.activeElement), 'Escape did not restore focus');

  await page.getByRole('button', { name: '选择模型', exact: true }).click();
  await page.getByText('暂无可用模型', { exact: true }).waitFor();
  check(!page.url().includes('/settings'), 'Model menu navigated to settings');
  await page.getByRole('button', { name: '配置供应商' }).click();
  check(page.url().endsWith('#/settings/providers'), 'Provider settings route missing');
  await page.getByRole('button', { name: '添加供应商', exact: true }).click();
  await page.getByLabel('供应商', { exact: true }).selectOption('openai');
  await page.locator('.provider-advanced > summary').click();
  await page.getByLabel('身份验证', { exact: true }).selectOption('environment');
  await page.getByLabel('凭据环境变量', { exact: true }).fill('OPENAI_API_KEY');
  for (const model of ['coding-small', 'coding-large', 'coding-small']) {
    await page.getByLabel('手动添加模型', { exact: true }).fill(model);
    await page.getByRole('button', { name: '添加模型', exact: true }).click();
  }
  await page.getByRole('button', { name: '保存', exact: true }).click();
  await persisted((settings) => settings.providers.length === 1 && settings.providers[0].models.length === 2);
  await page.getByRole('button', { name: '添加供应商', exact: true }).click();
  await page.getByLabel('供应商', { exact: true }).selectOption('deepseek');
  await page.locator('.provider-advanced > summary').click();
  await page.getByLabel('身份验证', { exact: true }).selectOption('environment');
  await page.getByLabel('凭据环境变量', { exact: true }).fill('DEEPSEEK_API_KEY');
  await page.getByLabel('手动添加模型', { exact: true }).fill('deepseek-chat');
  await page.getByRole('button', { name: '添加模型', exact: true }).click();
  await page.getByLabel('启用供应商', { exact: true }).uncheck();
  await page.getByRole('button', { name: '保存', exact: true }).click();
  await persisted((settings) => settings.providers.length === 2);
  await page.screenshot({ path: 'output/playwright/settings-providers.png' });
  await back();
  await page.getByRole('button', { name: '选择模型', exact: true }).click();
  check(await page.getByRole('listbox', { name: '可用模型' }).getByRole('option').count() === 2, 'Disabled provider models were included');
  await page.getByRole('searchbox', { name: '搜索模型' }).fill('large');
  check(await page.getByRole('listbox', { name: '可用模型' }).getByRole('option').count() === 1, 'Model search did not filter');
  await page.screenshot({ path: 'output/playwright/settings-models.png' });
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await persisted((settings) => settings.modelName === 'coding-large' && Boolean(settings.selectedProviderId));
  await page.reload();
  check(await page.getByRole('button', { name: '选择模型', exact: true }).innerText() === 'OpenAI / coding-large', 'Selected model did not persist');
  await page.getByRole('button', { name: '账户信息', exact: true }).click();
  const account = page.getByRole('dialog', { name: '账户信息' });
  check(await account.getByLabel('余额暂不可用', { exact: true }).count() === 2, 'Account does not list provider balances');
  await account.getByText('已停用', { exact: true }).waitFor();
  await page.screenshot({ path: 'output/playwright/settings-account.png' });
  await account.getByRole('button', { name: '基本信息', exact: true }).click();
  await page.getByLabel('显示名称').fill('DevFlow User');
  await page.getByRole('button', { name: '保存设置' }).click();
  await persisted((settings) => settings.displayName === 'DevFlow User');
  await page.screenshot({ path: 'output/playwright/settings-general.png' });

  await section('工具');
  await page.getByRole('checkbox', { name: '执行进程', exact: true }).uncheck();
  await page.getByRole('button', { name: '保存设置' }).click();
  await persisted((settings) => settings.tools.execute_process === false);
  await section('终端');
  await page.getByLabel('默认终端').selectOption('bash');
  await page.getByLabel('命令超时（秒）').fill('3600');
  await page.getByLabel('最大输出行数').fill('100000');
  await page.getByRole('button', { name: '保存设置' }).click();
  await persisted((settings) => settings.terminal.shell === 'bash' && settings.terminal.maxOutputLines === 100000);
  await section('记忆');
  await page.getByRole('button', { name: '添加记忆', exact: true }).click();
  await page.getByLabel('记忆标题').fill('Project conventions');
  await page.getByLabel('记忆内容').fill('Use TypeScript and keep changes scoped.');
  await page.getByLabel('适用范围').selectOption({ label: 'DevFlow' });
  await page.getByRole('button', { name: '保存', exact: true }).click();
  await persisted((settings) => settings.memory.entries.length === 1 && Boolean(settings.memory.entries[0].workspaceId));
  await page.getByRole('button', { name: '编辑 Project conventions' }).click();
  await page.getByLabel('记忆内容').fill('Use TypeScript.');
  await page.getByRole('button', { name: '保存', exact: true }).click();
  await page.getByRole('checkbox', { name: '启用 Project conventions' }).uncheck();
  await persisted((settings) => settings.memory.entries[0].content === 'Use TypeScript.' && !settings.memory.entries[0].enabled);
  await page.reload();
  await page.getByRole('heading', { name: '记忆', exact: true }).waitFor();
  await page.screenshot({ path: 'output/playwright/settings-memory.png' });
  await page.getByRole('button', { name: '删除 Project conventions' }).click();
  await page.getByRole('button', { name: '删除', exact: true }).click();
  await persisted((settings) => settings.memory.entries.length === 0);

  await section('供应商');
  await page.getByRole('checkbox', { name: '启用 OpenAI' }).uncheck();
  await persisted((settings) => !settings.modelName && !settings.selectedProviderId);
  await page.getByRole('checkbox', { name: '启用 OpenAI' }).check();
  await back();
  await page.getByRole('button', { name: '选择模型', exact: true }).click();
  await page.getByRole('option', { name: 'coding-small', exact: true }).click();
  await page.getByRole('button', { name: '设置', exact: true }).click();
  await section('供应商');
  await page.getByRole('button', { name: '编辑 OpenAI' }).click();
  await page.getByRole('button', { name: '移除 coding-small', exact: true }).click();
  await page.getByRole('button', { name: '保存', exact: true }).click();
  await persisted((settings) => !settings.modelName && settings.providers[0].models.length === 1);
  await page.getByRole('button', { name: '删除 DeepSeek' }).click();
  await page.getByRole('button', { name: '删除', exact: true }).click();
  await persisted((settings) => settings.providers.length === 1);

  await section('通用');
  await page.getByLabel('界面语言').selectOption('en');
  await page.getByRole('button', { name: '保存设置' }).click();
  await page.getByRole('button', { name: 'Back to workspace' }).waitFor();
  check(await page.locator('html').getAttribute('lang') === 'en', 'Settings did not translate');
  const enNav = page.getByRole('navigation', { name: 'Settings categories' });
  for (const name of ['Providers', 'Tools', 'Terminal', 'Memory', 'General']) {
    await enNav.getByRole('button', { name, exact: true }).click();
    const text = await page.locator('.wb-settings-page').innerText();
    check(!/[\u4e00-\u9fff]/.test(text.replace('简体中文', '')), `Untranslated settings section: ${name}`);
  }
  await page.getByRole('button', { name: 'Dark', exact: true }).click();
  await page.getByRole('button', { name: 'Save settings' }).click();
  await page.screenshot({ path: 'output/playwright/settings-dark-en.png' });
  await page.getByRole('button', { name: 'Light', exact: true }).click();
  await page.getByRole('button', { name: 'Save settings' }).click();
  await page.getByRole('button', { name: 'Back to workspace' }).click();
  await page.getByRole('button', { name: 'Account information', exact: true }).click();
  await page.getByRole('dialog', { name: 'Account information' }).getByText('DevFlow User', { exact: true }).waitFor();
  await page.keyboard.press('Escape');

  for (const [width, height] of [[390, 844], [320, 568]]) {
    await page.setViewportSize({ width, height });
    await page.reload();
    for (const name of ['Permission preset', 'Select model', 'Account information']) {
      await page.getByRole('button', { name, exact: true }).click();
      const panel = page.getByRole('dialog', { name, exact: true });
      const box = await panel.boundingBox();
      check(box && box.x >= 0 && box.y >= 0 && box.x + box.width <= width + 1 && box.y + box.height <= height + 1, `${name} overflows at ${width}`);
      await page.screenshot({ path: `output/playwright/settings-${name.replaceAll(' ', '-')}-${width}.png` });
      await page.keyboard.press('Escape');
    }
    await page.getByRole('button', { name: 'Settings', exact: true }).click();
    await page.getByRole('navigation', { name: 'Settings categories' }).waitFor();
    check(await page.locator('.settings-navigation > button').evaluateAll((buttons) => buttons.every((button) => {
      const box = button.getBoundingClientRect();
      const label = button.querySelector('span').getBoundingClientRect();
      return label.left >= box.left && label.right <= box.right;
    })), `Settings navigation labels overlap at ${width}`);
    await page.screenshot({ path: `output/playwright/settings-general-${width}.png` });
    await page.getByRole('navigation', { name: 'Settings categories' }).getByRole('button', { name: 'Providers' }).click();
    await page.getByRole('button', { name: 'Add provider', exact: true }).click();
    await page.screenshot({ path: `output/playwright/settings-editor-${width}.png` });
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Settings overflow at ${width}`);
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Back to workspace' }).click();
  }
  await page.getByRole('button', { name: 'Select model', exact: true }).click();
  await page.locator('.wb-chat-header h1').click();
  check(await page.getByRole('dialog').count() === 0, 'Outside click did not dismiss menu');
  check(errors.length === 0, `Browser errors: ${errors.join('; ')}`);
  return { permissions: 3, providerCrud: true, modelSelection: true, account: true, settings: ['general', 'providers', 'tools', 'terminal', 'memory'], persistence: true, i18n: ['zh-CN', 'en'], mobile: [390, 320], errors };
}
