import { spawn, spawnSync } from 'node:child_process';
import { access } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

const projectDirectory = fileURLToPath(new URL('../', import.meta.url));
const development = process.argv.includes('--dev');
let server;
let child;
let stopping = false;

async function stop(code) {
  if (stopping) return;
  stopping = true;
  if (child && child.exitCode === null) child.kill();
  await server?.close();
  process.exitCode = code;
}

try {
  const env = { ...process.env };
  delete env.ELECTRON_RUN_AS_NODE;
  delete env.DEVFLOW_RENDERER_URL;
  if (development) {
    const compiler = fileURLToPath(new URL('./bin/tsc', import.meta.resolve('typescript/package.json')));
    const compilation = spawnSync(process.execPath, [compiler, '-p', 'tsconfig.electron.json'], { cwd: projectDirectory, stdio: 'inherit', windowsHide: true });
    if (compilation.error || compilation.status !== 0) throw new Error('Electron compilation failed.');
    const { createServer } = await import('vite');
    server = await createServer({ root: projectDirectory, server: { host: '127.0.0.1', port: 5173, strictPort: false, open: false } });
    await server.listen();
    env.DEVFLOW_RENDERER_URL = server.resolvedUrls.local[0];
    console.log(`DevFlow desktop renderer: ${env.DEVFLOW_RENDERER_URL}`);
  } else {
    await access(new URL('../dist/index.html', import.meta.url));
    await access(new URL('../dist/electron/main/index.js', import.meta.url));
  }
  const { default: electron } = await import('electron');
  console.log('Starting DevFlow desktop...');
  child = spawn(electron, [projectDirectory], { cwd: projectDirectory, env, stdio: 'inherit', windowsHide: false });
  child.once('error', async (error) => { console.error(error.message); await stop(1); });
  child.once('exit', async (code) => { await stop(code ?? 0); });
  process.once('SIGINT', () => { void stop(0); });
  process.once('SIGTERM', () => { void stop(0); });
} catch (error) {
  console.error(error instanceof Error ? error.message : 'Could not launch DevFlow.');
  if (!development) console.error('Run npm run build:desktop before npm run start:desktop.');
  await stop(1);
}
