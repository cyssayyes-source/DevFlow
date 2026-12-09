async (page) => {
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  const base = new URL('/', page.url()).href;
  await page.addInitScript(() => {
    window.__backendState = { phase: 'starting', health: null, capabilities: [], code: null, backendExit: null, shutdown: null };
    window.devflowDesktop = {
      getBackendStatus: async () => window.__backendState,
      selectWorkspaceDirectory: async () => null,
      prepareProviderConnection: async () => ({ ok: true, bindingId: 'startup-test-binding' }),
      testProviderConnection: async () => ({ ok: false, code: 'network' }),
      cancelProviderConnection: async () => {},
    };
    window.__pendingFrames = new Set();
    const request = window.requestAnimationFrame.bind(window);
    const cancel = window.cancelAnimationFrame.bind(window);
    window.requestAnimationFrame = (callback) => {
      const id = request((time) => { window.__pendingFrames.delete(id); callback(time); });
      window.__pendingFrames.add(id);
      return id;
    };
    window.cancelAnimationFrame = (id) => { window.__pendingFrames.delete(id); cancel(id); };
  });
  await page.clock.install();
  await page.evaluate(() => window.__clearWorkbenchChunkRequests());
  await page.goto(`${base}?startup=1`);
  await page.locator('canvas').waitFor();
  const startupWorkbenchRequests = await page.evaluate(() => window.__getWorkbenchChunkRequests());
  check(startupWorkbenchRequests.length === 0, 'Workbench code loaded before backend readiness');
  await page.clock.pauseAt((await page.evaluate(() => Date.now())) + 50);
  await page.evaluate(() => { window.__startupCanvas = document.querySelector('canvas'); });
  check(await page.getByRole('button', { name: '设置', exact: true }).count() === 0, 'Workbench mounted behind startup');
  await page.clock.runFor(100);
  check(await page.locator('canvas').getAttribute('data-phase') === 'FLOW', 'Startup did not begin with FLOW');
  check(await page.locator('canvas').evaluate((canvas) => {
    const pixels = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
    let ink = 0;
    for (let i = 0; i < pixels.length; i += 4) if (pixels[i + 3] > 0 && pixels[i] < 180) ink++;
    return ink > 100;
  }), 'Startup canvas is blank');
  await page.clock.runFor(2600);
  check(await page.locator('canvas').getAttribute('data-phase') === 'CONVERGE', 'Missing convergence phase');
  await page.screenshot({ path: 'output/playwright/startup-converge.png' });
  await page.clock.runFor(1400);
  check(await page.locator('canvas').getAttribute('data-phase') === 'HOLD', 'Missing hold phase');
  await page.screenshot({ path: 'output/playwright/startup-hold.png' });
  await page.clock.runFor(3500);
  check(await page.locator('canvas').count() === 1, 'Animation completion exposed an unready workbench');
  const frameAfterCycle = await page.locator('canvas').evaluate((canvas) => canvas.toDataURL());
  await page.clock.runFor(700);
  check(await page.locator('canvas').evaluate((canvas, original) => canvas.toDataURL() !== original, frameAfterCycle), 'Waiting animation stopped after one cycle');
  check(await page.getByRole('button', { name: '设置', exact: true }).count() === 0, 'Workbench mounted before backend readiness');
  await page.evaluate(() => { window.__backendState.phase = 'failed'; window.__backendState.code = 'BACKEND_STARTUP_TIMEOUT'; });
  await page.clock.runFor(300);
  await page.getByRole('alert').waitFor();
  check(await page.locator('canvas').count() === 1, 'Startup failure exposed the workbench');
  await page.evaluate(() => { window.__backendState.phase = 'reconciling'; });
  await page.clock.runFor(300);
  check(await page.getByRole('button', { name: '设置', exact: true }).count() === 0, 'Reconciliation exposed the workbench');
  await page.clock.resume();
  await page.evaluate(() => { window.__backendState.phase = 'ready'; window.__backendState.code = null; });
  await page.getByRole('button', { name: '设置', exact: true }).waitFor();
  const readyWorkbenchRequests = await page.evaluate(() => window.__getWorkbenchChunkRequests());
  check(readyWorkbenchRequests.length > 0, 'Workbench code was not loaded after backend readiness');
  check(await page.locator('canvas').count() === 0, 'Startup canvas still mounted');
  check(!new URL(page.url()).searchParams.has('startup'), 'Startup marker not consumed');
  check(await page.evaluate(() => window.__startupCanvas.width === 0 && window.__startupCanvas.height === 0 && window.__pendingFrames.size === 0), 'Startup buffers or RAF not released');
  await page.reload();
  await page.locator('canvas').waitFor();
  check(await page.getByRole('button', { name: '设置', exact: true }).count() === 0, 'Reload exposed the workbench before checking readiness');
  await page.evaluate(() => { window.__backendState.phase = 'ready'; });
  await page.getByRole('button', { name: '设置', exact: true }).waitFor();
  check(await page.locator('canvas').count() === 0, 'Reload replayed startup');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(`${base}?startup=1`);
  await page.locator('canvas').waitFor();
  await page.waitForTimeout(500);
  check(await page.getByRole('button', { name: '设置', exact: true }).count() === 0, 'Reduced motion bypassed backend readiness');
  await page.evaluate(() => { window.__backendState.phase = 'ready'; });
  await page.getByRole('button', { name: '设置', exact: true }).waitFor();
  check(await page.locator('canvas').count() === 0, 'Reduced-motion startup did not complete');
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto(`${base}?view=splash`);
  await page.locator('canvas').waitFor();
  await page.clock.pauseAt((await page.evaluate(() => Date.now())) + 50);
  await page.clock.runFor(8000);
  check(await page.locator('canvas').count() === 1, 'Preview stopped looping');
  console.log('Startup: readiness gate, failure/reconciliation, animation cleanup, reload, reduced motion and preview passed.');
}
