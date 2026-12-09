import { readFile, mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { preview } from 'vite';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
let server, browser;
try {
  await mkdir('output/playwright', { recursive: true });
  server = await preview({ preview: { host: '127.0.0.1', port: 0 } });
  browser = await chromium.launch({ channel: 'msedge', headless: true });
  const run = new Function(`return (${await readFile(new URL('./startup.playwright.js', import.meta.url), 'utf8')});`)();
  for (const viewport of [{ width: 1440, height: 1000 }, { width: 390, height: 844 }]) {
    const context = await browser.newContext({ viewport });
    try {
      const page = await context.newPage();
      const failures = [];
      const workbenchRequests = [];
      page.on('pageerror', (error) => failures.push(`pageerror: ${error.message}`));
      page.on('requestfailed', (request) => failures.push(`requestfailed: ${request.url()} (${request.failure()?.errorText})`));
      page.on('request', (request) => {
        if (request.url().includes('/Workbench-')) workbenchRequests.push(request.url());
      });
      await page.exposeFunction('__getWorkbenchChunkRequests', () => workbenchRequests.slice());
      await page.exposeFunction('__clearWorkbenchChunkRequests', () => { workbenchRequests.length = 0; });
      page.setDefaultTimeout(10_000);
      await page.goto(`http://127.0.0.1:${server.httpServer.address().port}`);
      try { await run(page); }
      catch (error) {
        console.error('Startup page failure:', await page.evaluate(() => ({
          text: document.body.innerText, bridge: Boolean(window.devflowDesktop), state: window.__backendState,
          canvases: document.querySelectorAll('canvas').length,
          resources: performance.getEntriesByType('resource').map((entry) => entry.name).slice(-12),
        })));
        console.error('Browser failures:', failures);
        throw error;
      }
    } finally { await context.close(); }
  }
} finally {
  await browser?.close();
  if (server) await new Promise((resolve, reject) => server.httpServer.close((error) => error ? reject(error) : resolve()));
}
