async (page) => {
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  const base = new URL('/', page.url()).href;
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(base);
  await page.evaluate(async () => {
    const { initialData } = await import('/src/renderer/features/workbench/fixtures.ts');
    localStorage.setItem('devflow.workbench.v1', JSON.stringify(initialData));
  });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.reload();
  await page.getByRole('button', { name: '新会话', exact: true }).waitFor();
  check(await page.locator('canvas').count() === 0, 'Workbench runs an unnecessary splash canvas');
  await page.screenshot({ path: 'output/playwright/workbench-desktop-zh.png' });
  await page.getByRole('button', { name: '查看 desktop/src/renderer/components/splash/config.ts', exact: true }).click();
  await page.getByRole('region', { name: 'config.ts 源代码' }).waitFor();
  check((await page.locator('.resources-code').innerText()).includes('export const CONFIG'), 'Viewer does not show real source');
  await page.screenshot({ path: 'output/playwright/workbench-file.png' });
  await page.getByRole('button', { name: '返回文件列表' }).click();

  await page.getByRole('button', { name: '设置', exact: true }).click();
  await page.getByLabel('界面语言').selectOption('en');
  await page.getByRole('button', { name: '保存设置' }).click();
  await page.getByRole('button', { name: 'Back to workspace' }).click();
  await page.getByRole('button', { name: 'New chat', exact: true }).waitFor();
  check(await page.locator('html').getAttribute('lang') === 'en', 'Document language did not change');
  check(await page.getByText('Local service disconnected', { exact: true }).isVisible(), 'Composer was not translated');
  check(await page.getByRole('heading', { name: 'Sources', exact: true }).isVisible(), 'Resources were not translated');
  await page.screenshot({ path: 'output/playwright/workbench-desktop-en.png' });
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  await page.getByRole('textbox', { name: 'Task description' }).fill('Keep this draft across reloads.');
  await page.getByRole('button', { name: 'Send task' }).click();
  check((await page.getByRole('alert').innerText()).includes('Task service is disconnected. Your draft is saved.'), 'Disconnected send was not explained');
  check(await page.getByRole('alert').getByRole('button', { name: 'Connection settings', exact: true }).isVisible(), 'Connection settings action is missing');
  check(await page.getByRole('textbox', { name: 'Task description' }).inputValue() === 'Keep this draft across reloads.', 'Disconnected send lost draft');
  await page.reload();
  await page.getByRole('textbox', { name: 'Task description' }).waitFor();
  check(await page.getByRole('textbox', { name: 'Task description' }).inputValue() === 'Keep this draft across reloads.', 'Reload lost draft');
  check(await page.locator('html').getAttribute('lang') === 'en', 'Reload lost language');

  await page.getByLabel('Chat actions').click();
  await page.getByRole('button', { name: 'Rename', exact: true }).click();
  await page.getByLabel('Chat name', { exact: true }).fill('UI regression draft');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await page.getByRole('button', { name: 'Search chats' }).click();
  await page.getByRole('textbox', { name: 'Search titles or conversations' }).fill('UI regression');
  check(await page.locator('.wb-search-results > button').count() === 1, 'Search does not filter');
  await page.locator('.wb-search-results > button').click();
  await page.getByLabel('Chat actions').click();
  await page.locator('.wb-menu-items').getByRole('button', { name: 'Archived chats' }).click();
  await page.locator('.wb-rail').getByRole('button', { name: 'Archived chats' }).click();
  await page.locator('.wb-chat-list').getByRole('button', { name: 'UI regression draft' }).click();
  check(await page.getByRole('heading', { name: 'UI regression draft' }).isVisible(), 'Archive restore failed');

  await page.getByRole('button', { name: 'Add workspace', exact: true }).click();
  await page.getByText('Open DevFlow desktop to choose a local folder.', { exact: true }).waitFor();
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  await page.evaluate(() => {
    window.devflowDesktop = { selectWorkspaceDirectory: async () => ({ name: 'test-project', path: 'D:/Projects/test-project' }) };
  });
  await page.getByRole('button', { name: 'Add workspace', exact: true }).click();
  await page.getByRole('button', { name: 'Choose folder', exact: true }).click();
  await page.getByRole('textbox', { name: 'Name', exact: true }).fill('Test project');
  await page.getByRole('button', { name: 'Add', exact: true }).click();
  check(await page.locator('.wb-sidebar-footer').innerText() === 'D:/Projects/test-project', 'Workspace selection failed');
  await page.locator('input[type=file]').setInputFiles({ name: 'example.ts', mimeType: 'text/plain', buffer: Buffer.from('export const message = "Hello";') });
  await page.getByRole('button', { name: 'Remove example.ts' }).waitFor();
  await page.getByRole('button', { name: 'Toggle resources' }).click();
  if (!(await page.getByRole('button', { name: 'View example.ts' }).isVisible())) await page.getByRole('button', { name: 'Toggle resources' }).click();
  await page.getByRole('button', { name: 'View example.ts' }).click();
  check((await page.locator('.resources-code').innerText()).includes('Hello'), 'Attached source was not read');
  await page.getByRole('button', { name: 'Close resources' }).click();
  await page.getByRole('button', { name: 'Remove example.ts' }).click();

  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByRole('button', { name: 'Dark', exact: true }).click();
  await page.getByRole('button', { name: 'Save settings' }).click();
  check(await page.locator('html').getAttribute('data-theme') === 'dark', 'Dark theme failed');
  await page.getByRole('button', { name: 'Back to workspace' }).click();
  await page.screenshot({ path: 'output/playwright/workbench-dark-en.png' });
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByRole('button', { name: 'Light', exact: true }).click();
  await page.getByLabel('Display language').selectOption('zh-CN');
  await page.getByRole('button', { name: 'Save settings' }).click();
  await page.getByRole('button', { name: '返回工作台' }).click();
  await page.locator('.wb-chat-list').getByRole('button', { name: '优化启动动画的绘制性能' }).click();

  const dimensions = [];
  for (const [width, height] of [[2560, 1440], [1440, 900], [768, 1024], [390, 844], [320, 568]]) {
    await page.setViewportSize({ width, height });
    await page.reload();
    await page.locator('.wb-composer').waitFor();
    const bounds = await page.locator('.wb-composer').boundingBox();
    check(bounds && bounds.x >= 0 && bounds.x + bounds.width <= width + 1 && bounds.y + bounds.height <= height, `Composer overflow at ${width}`);
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Horizontal overflow at ${width}`);
    if (width <= 390) {
      await page.getByRole('button', { name: '切换侧栏' }).click();
      await page.getByRole('button', { name: '搜索会话' }).waitFor();
      await page.keyboard.press('Escape');
      check(await page.locator('.wb-sidebar').count() === 0, 'Mobile drawer does not close');
    }
    await page.screenshot({ path: `output/playwright/workbench-${width}.png` });
    dimensions.push({ width, height });
  }
  check(errors.length === 0, `Browser errors: ${errors.join('; ')}`);
  return { i18n: ['zh-CN', 'en'], checks: ['source-viewer', 'settings', 'persistent-draft', 'offline-send', 'search', 'rename', 'archive-restore', 'workspace', 'attachment', 'theme', 'responsive'], dimensions, errors };
}
