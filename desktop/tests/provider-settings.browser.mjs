import { readFile, mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { createServer } from 'vite';

const require = createRequire(import.meta.url);
const desktop = fileURLToPath(new URL('../', import.meta.url));
const { chromium } = require(process.env.DEVFLOW_PLAYWRIGHT_MODULE || 'playwright');
let server, browser;
try {
  await mkdir(path.resolve('output/playwright'), { recursive: true });
  server = await createServer({ root: desktop, server: { host: '127.0.0.1', port: 0 } });
  await server.listen();
  browser = await chromium.launch({ headless: true, channel: process.env.DEVFLOW_BROWSER_CHANNEL || 'msedge' });
  for (const name of ['settings', 'provider-connection']) {
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
    try {
      const page = await context.newPage();
      page.setDefaultTimeout(10_000);
      await page.goto(`http://127.0.0.1:${server.httpServer.address().port}`);
      const source = await readFile(new URL(`./${name}.playwright.js`, import.meta.url), 'utf8');
      const run = new Function(`return (${source.trim()});`)();
      console.log(name, JSON.stringify(await run(page)));
    } finally { await context.close(); }
  }
} finally {
  await browser?.close();
  await server?.close();
}
