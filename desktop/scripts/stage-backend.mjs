import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { cp, lstat, mkdir, mkdtemp, readFile, readdir, realpath, rename, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { compileBackend } from './compile-backend.mjs';

const execute = promisify(execFile);
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const root = path.dirname(desktop);
const destination = path.join(desktop, '.backend-runtime');
const download = process.argv.includes('--download-dependencies');
const replace = process.argv.includes('--replace');
if (process.platform !== 'win32' || process.argv.slice(2).some((arg) => !['--download-dependencies', '--replace'].includes(arg))) {
  throw new Error('Windows staging accepts only --download-dependencies and --replace');
}
const run = (program, args) => execute(program, args, { cwd: root, windowsHide: true, timeout: 120_000,
  maxBuffer: 4 * 1024 * 1024, encoding: 'utf8' });
const hash = async (file) => createHash('sha256').update(await readFile(file)).digest('hex');
const existing = await lstat(destination).catch((error) => { if (error.code === 'ENOENT') return null; throw error; });
if (existing) {
  if (!replace) throw new Error('Backend runtime already exists; close DevFlow and use --replace to rebuild');
  if (!existing.isDirectory() || existing.isSymbolicLink() || await realpath(destination) !== destination) throw new Error('Invalid existing runtime directory');
  const manifest = JSON.parse(await readFile(path.join(destination, 'build.json'), 'utf8'));
  if (manifest.owner !== 'devflow-desktop-runtime' || manifest.format !== 1) throw new Error('Runtime directory is not owned by this builder');
}
const stage = await mkdtemp(path.join(desktop, '.backend-stage-'));
let published = false;
try {
  const sourcePython = (await run(path.join(root, '.venv/Scripts/python.exe'),
    ['-I', '-c', 'import sys; print(sys._base_executable)'])).stdout.trim();
  const source = await realpath(path.dirname(sourcePython));
  const interpreter = path.join(stage, 'python');
  const application = path.join(stage, 'application');
  const wheels = path.join(stage, 'wheels');
  const requirements = path.join(stage, 'requirements.txt');
  await mkdir(application);
  await mkdir(wheels);
  await cp(source, interpreter, { recursive: true, dereference: true, filter: (entry) => {
    const relative = path.relative(source, entry).replaceAll('\\', '/');
    return relative !== 'Lib/site-packages' && !relative.split('/').includes('__pycache__');
  } });
  const executable = path.join(interpreter, 'python.exe');
  await run('uv', ['export', '--locked', '--extra', 'agent', '--extra', 'index', '--extra', 'telemetry', '--no-dev', '--no-emit-project',
    '--format', 'requirements-txt', '--output-file', requirements]);
  await run('uv', ['build', '--offline', '--wheel', '--out-dir', wheels]);
  await run('uv', ['pip', 'install', ...(download ? [] : ['--offline']), '--python', executable,
    '--target', application, '--require-hashes', '--requirements', requirements]);
  const candidates = (await readdir(wheels)).filter((name) => name.endsWith('.whl'));
  if (candidates.length !== 1) throw new Error('Expected one backend wheel');
  const wheel = path.join(wheels, candidates[0]);
  await run('uv', ['pip', 'install', '--offline', '--python', executable, '--target', application, '--no-deps', wheel]);
  await compileBackend(executable, stage);
  const manifest = { owner: 'devflow-desktop-runtime', format: 1, platform: 'win32',
    python_sha256: await hash(executable), wheel_sha256: await hash(wheel),
    lock_sha256: await hash(path.join(root, 'uv.lock')) };
  await writeFile(path.join(stage, 'build.json'), JSON.stringify(manifest, null, 2) + '\n');
  let old;
  if (existing) {
    old = path.join(desktop, `.backend-old-${path.basename(stage).slice('.backend-stage-'.length)}`);
    await rename(destination, old);
  }
  try { await rename(stage, destination); published = true; }
  catch (error) { if (old) await rename(old, destination); throw error; }
  if (old) {
    if (path.dirname(old) !== desktop || !(await lstat(old)).isDirectory() || (await lstat(old)).isSymbolicLink()) {
      throw new Error('Refused unsafe old runtime cleanup');
    }
    await rm(old, { recursive: true });
  }
  console.log(JSON.stringify({ directory: destination, ...manifest }));
} finally {
  if (!published) {
    if (path.dirname(stage) !== desktop || !path.basename(stage).startsWith('.backend-stage-')) throw new Error('Invalid staging cleanup path');
    await rm(stage, { recursive: true, force: true, maxRetries: 3, retryDelay: 200 });
  }
}
