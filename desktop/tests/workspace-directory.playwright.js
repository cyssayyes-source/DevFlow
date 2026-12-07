async (page) => {
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(new URL('/', page.url()).href);
  await page.evaluate(() => localStorage.removeItem('devflow.workbench.v1'));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.reload();
  const open = () => page.getByRole('button', { name: '添加工作区', exact: true }).first().click();
  const dialog = page.getByRole('dialog', { name: '添加工作区', exact: true });
  const add = dialog.getByRole('button', { name: '添加', exact: true });
  await open();
  check(await dialog.getByRole('textbox').count() === 1, 'Workspace path is still editable');
  check(await dialog.getByRole('button', { name: '选择文件夹', exact: true }).isDisabled(), 'Browser exposed native action');
  await dialog.getByText('请在 DevFlow 桌面版中选择本机文件夹。', { exact: true }).waitFor();
  check(await add.isDisabled(), 'Can add a workspace without choosing a directory');
  await dialog.getByRole('button', { name: '取消', exact: true }).click();

  // Substitute only the native boundary; the UI and persistence use their production code.
  await page.evaluate(() => {
    window.pickerCalls = 0;
    window.pickResult = null;
    window.devflowDesktop = {
      selectWorkspaceDirectory: async () => {
        window.pickerCalls++;
        if (window.pickResult === 'error') throw new Error('native failure');
        if (window.pickResult === 'pending') return new Promise((resolve) => { window.resolvePicker = resolve; });
        return window.pickResult;
      },
    };
  });
  await open();
  await dialog.getByRole('button', { name: '选择文件夹', exact: true }).click();
  check(await dialog.getByRole('alert').count() === 0 && await add.isDisabled(), 'Cancel became an error or created a path');
  await page.evaluate(() => { window.pickResult = 'error'; });
  await dialog.getByRole('button', { name: '选择文件夹', exact: true }).click();
  await dialog.getByRole('alert').waitFor();
  check(await add.isDisabled(), 'Failed selection enabled Add');
  await page.evaluate(() => { window.pickResult = { name: '测试项目', path: 'D:\\Projects\\中文 folder\\测试项目' }; });
  await dialog.getByRole('button', { name: '选择文件夹', exact: true }).click();
  check(await dialog.getByLabel('名称', { exact: true }).inputValue() === '测试项目', 'Directory name did not populate project name');
  check(await dialog.getByRole('alert').count() === 0, 'Retry left the previous error');
  const change = dialog.getByRole('button', { name: '更换文件夹', exact: true });
  check(await change.innerText() === 'D:\\Projects\\中文 folder\\测试项目', 'Full native path was not displayed');
  await page.evaluate(() => { window.pickResult = null; });
  await change.click();
  check(await change.innerText() === 'D:\\Projects\\中文 folder\\测试项目', 'Cancel discarded the selected directory');
  await dialog.getByLabel('名称', { exact: true }).fill('My project');
  await page.evaluate(() => { window.pickResult = { name: 'other', path: 'D:\\Projects\\other' }; });
  await change.click();
  check(await dialog.getByLabel('名称', { exact: true }).inputValue() === 'My project', 'Reselection overwrote a custom name');
  await page.screenshot({ path: 'output/playwright/workspace-directory-desktop.png' });
  await add.click();
  await dialog.waitFor({ state: 'detached' });
  check(await page.locator('.wb-sidebar-footer').innerText() === 'D:\\Projects\\other', 'Selected workspace is not active');
  await page.waitForFunction(() => JSON.parse(localStorage.getItem('devflow.workbench.v1') || '{}').workspaces?.length === 1);
  await page.reload();
  check(await page.locator('.wb-sidebar-footer').innerText() === 'D:\\Projects\\other', 'Native path did not persist');
  check(await page.locator('.wb-project.selected > button').first().innerText() === 'My project', 'Custom project name did not persist');

  await page.evaluate(() => { window.devflowDesktop = { selectWorkspaceDirectory: () => new Promise((resolve) => { window.resolvePicker = resolve; }) }; });
  await open();
  await dialog.getByRole('button', { name: '选择文件夹', exact: true }).click();
  check(await dialog.getByRole('button', { name: '选择文件夹', exact: true }).isDisabled(), 'Repeated native dialogs are possible');
  await dialog.getByRole('button', { name: '取消', exact: true }).click();
  await page.evaluate(() => window.resolvePicker({ name: 'late', path: 'D:\\Projects\\late' }));
  check(await page.getByRole('dialog').count() === 0, 'Late native response reopened dialog');
  check(await page.locator('.wb-project').count() === 1, 'Late response created a workspace');

  await page.setViewportSize({ width: 320, height: 568 });
  await page.reload();
  await page.getByRole('button', { name: '切换侧栏' }).click();
  await page.evaluate(() => { window.devflowDesktop = { selectWorkspaceDirectory: async () => ({ name: 'very-long-project', path: 'D:\\Projects\\organization-with-a-long-name\\workspace-with-a-long-directory-name\\very-long-project' }) }; });
  await open();
  await dialog.getByRole('button', { name: '选择文件夹', exact: true }).click();
  check(await change.evaluate((element) => element.scrollWidth <= element.clientWidth), 'Long folder path overflows');
  await page.screenshot({ path: 'output/playwright/workspace-directory-mobile.png' });
  await dialog.getByRole('button', { name: '取消', exact: true }).click();
  check(errors.length === 0, errors.join('; '));
  return { nativeBoundary: 'mocked', browserFallback: true, fullPath: true, cancellation: true, retry: true, preservedName: true, persistence: true, mobile: true, errors };
}
