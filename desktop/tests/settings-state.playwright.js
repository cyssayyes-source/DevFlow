async (page) => {
  const check = (value, message) => { if (!value) throw new Error(message); };
  const base = new URL(page.url()).origin;
  const key = 'devflow.workbench.v1';
  await page.route('**/__settings_state_test__', (route) => route.fulfill({ contentType: 'text/html', body: '<!doctype html><html><body><div id="test-root"></div></body></html>' }));
  await page.goto(`${base}/__settings_state_test__`);
  await page.evaluate(async (key) => {
    const { initialData } = await import('/src/renderer/features/workbench/fixtures.ts');
    const legacy = structuredClone(initialData);
    legacy.settings = { locale: 'zh-CN', theme: 'light', modelName: 'legacy-model', serviceUrl: 'http://127.0.0.1:8000', permission: 'read-only' };
    legacy.conversations[0].draft = 'Preserve this migration draft';
    localStorage.setItem(key, JSON.stringify(legacy));
  }, key);
  const mount = async () => {
    await page.evaluate(async () => {
      const React = await import('/node_modules/.vite/deps/react.js');
      const ReactDOM = await import('/node_modules/.vite/deps/react-dom_client.js');
      const createRoot = ReactDOM.createRoot ?? ReactDOM.default.createRoot;
      const createElement = React.createElement ?? React.default.createElement;
      const { useWorkbench } = await import('/src/renderer/features/workbench/useWorkbench.ts');
      function Probe() { window.__settingsStore = useWorkbench(); return null; }
      window.__settingsRoot = createRoot(document.getElementById('test-root'));
      window.__settingsRoot.render(createElement(Probe));
    });
    await page.waitForFunction(() => Boolean(window.__settingsStore));
  };
  await mount();
  const migrated = await page.evaluate(() => window.__settingsStore.data);
  check(migrated.settings.permission === 'deny', 'Legacy read-only did not migrate');
  check(migrated.settings.modelName === 'legacy-model', 'Legacy model was lost');
  check(migrated.conversations[0].draft === 'Preserve this migration draft', 'Draft was lost during migration');
  check(migrated.settings.providers.length === 0 && Object.keys(migrated.settings.tools).length === 6, 'Settings defaults missing');
  await page.evaluate(() => {
    const store = window.__settingsStore;
    store.updateSettings({
      permission: 'allow', displayName: 'Developer',
      providers: [{ id: 'provider-test', name: 'Test provider', protocol: 'openai-compatible', baseUrl: 'https://example.com/v1', credentialEnv: 'TEST_API_KEY', models: ['model-a', 'model-b'], enabled: true }],
      selectedProviderId: 'provider-test', modelName: 'model-b',
      terminal: { shell: 'bash', timeoutSeconds: 240, maxOutputLines: 1000 },
      tools: { ...store.data.settings.tools, read_file: false },
      memory: { enabled: true, entries: [{ id: 'memory-test', title: 'Project convention', content: 'Keep functions small.', workspaceId: 'devflow', enabled: true }] },
    });
  });
  await page.waitForFunction(() => window.__settingsStore.data.settings.selectedProviderId === 'provider-test');
  const rejected = await page.evaluate(() => {
    const store = window.__settingsStore;
    const patches = [
      { permission: 'unrecognized' },
      { serviceUrl: 'javascript:alert(1)' },
      { terminal: { ...store.data.settings.terminal, timeoutSeconds: 0 } },
      { providers: [{ ...store.data.settings.providers[0], baseUrl: 'https://user:password@example.com' }] },
      { providers: [{ ...store.data.settings.providers[0], credentialEnv: 'secret-key-value!' }] },
      { memory: { enabled: true, entries: [{ ...store.data.settings.memory.entries[0], workspaceId: 'missing' }] } },
    ];
    return patches.map((patch) => { try { store.updateSettings(patch); return false; } catch { return true; } });
  });
  check(rejected.every(Boolean), 'Invalid settings were accepted');
  await page.waitForFunction((key) => JSON.parse(localStorage.getItem(key)).settings.modelName === 'model-b', key);
  await page.evaluate(() => window.__settingsRoot.unmount());
  await page.reload();
  await mount();
  const restored = await page.evaluate(() => window.__settingsStore.data.settings);
  check(restored.permission === 'allow' && restored.selectedProviderId === 'provider-test', 'Permission/model selection did not persist');
  check(restored.terminal.timeoutSeconds === 240 && !restored.tools.read_file && restored.memory.entries.length === 1, 'Management settings did not persist');
  await page.evaluate(() => window.__settingsStore.updateSettings({ providers: [] }));
  await page.waitForFunction(() => window.__settingsStore.data.settings.modelName === '');
  check(await page.evaluate(() => window.__settingsStore.data.settings.selectedProviderId === ''), 'Deleted provider kept an invalid model selection');
  await page.evaluate(() => window.__settingsRoot.unmount());
  return { migration: true, persistence: true, rejectedInvalidUpdates: rejected.length, providerSelectionCleanup: true };
}
