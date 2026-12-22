import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { cp, lstat, mkdir, mkdtemp, readFile, readdir, realpath, rename, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { packager } from '@electron/packager';
import { verifyWindowsPackage } from './verify-windows-package.mjs';

const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const root = path.dirname(desktop);
const runtime = path.join(desktop, '.backend-runtime');
const output = path.join(desktop, 'release');
const execute = promisify(execFile);
if (process.platform !== 'win32' || process.arch !== 'x64' || process.argv.length !== 2) {
  throw new Error('This builder supports only Windows x64 with no additional arguments');
}
const npmCli = process.env.npm_execpath ?? path.join(path.dirname(process.execPath), 'node_modules/npm/bin/npm-cli.js');
const run = async (program, args, cwd = desktop) => {
  const result = await execute(program, args, { cwd, windowsHide: true, timeout: 180_000,
    encoding: 'utf8', maxBuffer: 4 * 1024 * 1024 });
  if (result.stdout) process.stdout.write(result.stdout);
  return result;
};
async function hash(file) {
  const digest = createHash('sha256');
  for await (const chunk of createReadStream(file)) digest.update(chunk);
  return digest.digest('hex');
}
async function inventory(directory, prefix = '') {
  const files = [];
  for (const name of (await readdir(directory)).sort()) {
    const file = path.join(directory, name);
    const info = await lstat(file);
    if (info.isSymbolicLink()) throw new Error('Package input/output cannot contain symbolic links');
    const relative = prefix ? `${prefix}/${name}` : name;
    if (info.isDirectory()) files.push(...await inventory(file, relative));
    else if (info.isFile()) files.push({ path: relative, size_bytes: info.size, sha256: await hash(file) });
    else throw new Error('Package contains a non-file resource');
  }
  return files;
}
async function rejectLinks(directory) {
  for (const item of await readdir(directory, { withFileTypes: true })) {
    if (item.isSymbolicLink() || !item.isDirectory() && !item.isFile()) throw new Error('Invalid runtime resource');
    if (item.isDirectory()) await rejectLinks(path.join(directory, item.name));
  }
}
async function cachedElectron(archiveName, expectedHash) {
  if (!process.env.LOCALAPPDATA) return undefined;
  const cache = path.join(process.env.LOCALAPPDATA, 'electron/Cache');
  const entries = await readdir(cache, { withFileTypes: true }).catch((error) => {
    if (error.code === 'ENOENT') return [];
    throw error;
  });
  for (const entry of entries) {
    if (!entry.isDirectory() || !/^[a-f0-9]{64}$/.test(entry.name)) continue;
    const directory = path.join(cache, entry.name);
    const file = path.join(directory, archiveName);
    const info = await lstat(file).catch((error) => { if (error.code === 'ENOENT') return null; throw error; });
    if (info?.isFile() && !info.isSymbolicLink() && await hash(file) === expectedHash) return directory;
  }
  return undefined;
}
const runtimeInfo = await lstat(runtime);
if (!runtimeInfo.isDirectory() || runtimeInfo.isSymbolicLink() || await realpath(runtime) !== runtime) throw new Error('Invalid runtime layout');
const backend = JSON.parse(await readFile(path.join(runtime, 'build.json'), 'utf8'));
if (backend.owner !== 'devflow-desktop-runtime' || backend.format !== 1 || backend.platform !== 'win32'
  || backend.lock_sha256 !== await hash(path.join(root, 'uv.lock'))
  || backend.python_sha256 !== await hash(path.join(runtime, 'python/python.exe'))) {
  throw new Error('Runtime is stale or invalid; first run node scripts/stage-backend.mjs --replace');
}
await run(process.execPath, [npmCli, 'run', 'build:desktop']);
const metadata = JSON.parse(await readFile(path.join(desktop, 'package.json'), 'utf8'));
const lock = JSON.parse(await readFile(path.join(desktop, 'package-lock.json'), 'utf8'));
const wheel = path.join(runtime, 'wheels', `devflow_backend-${metadata.version}-py3-none-any.whl`);
if (lock.version !== metadata.version || lock.packages[''].version !== metadata.version
  || backend.wheel_sha256 !== await hash(wheel)) {
  throw new Error('Desktop and staged backend must have the same locked release version');
}
const electronVersion = lock.packages['node_modules/electron'].version;
if (metadata.devDependencies.electron !== electronVersion) throw new Error('Electron must use an exact locked version');
const archiveName = `electron-v${electronVersion}-win32-x64.zip`;
const electronChecksums = JSON.parse(await readFile(path.join(desktop, 'node_modules/electron/checksums.json'), 'utf8'));
const archiveSha256 = electronChecksums[archiveName];
if (typeof archiveSha256 !== 'string' || !/^[a-f0-9]{64}$/.test(archiveSha256)) throw new Error('Locked Electron archive checksum is missing');
const electronZipDir = await cachedElectron(archiveName, archiveSha256);
const stage = await mkdtemp(path.join(desktop, '.package-stage-'));
try {
  const source = path.join(stage, 'source');
  const resources = path.join(stage, 'backend-runtime');
  await mkdir(source);
  // Only built assets, locked production dependencies and the explicit runtime enter the package.
  for (const name of ['package.json', 'package-lock.json', 'dist']) {
    await cp(path.join(desktop, name), path.join(source, name), { recursive: true, errorOnExist: true, force: false });
  }
  await run(process.execPath, [npmCli, 'ci', '--omit=dev', '--ignore-scripts', '--offline', '--no-audit', '--no-fund'], source);
  await mkdir(resources);
  console.log('Checking and staging the fixed backend runtime.');
  for (const name of ['python', 'application', 'build.json']) {
    const info = await lstat(path.join(runtime, name));
    if (info.isSymbolicLink() || !info.isDirectory() && !info.isFile()) throw new Error('Invalid runtime resource');
    if (info.isDirectory()) await rejectLinks(path.join(runtime, name));
    await cp(path.join(runtime, name), path.join(resources, name), { recursive: true, errorOnExist: true, force: false });
  }
  console.log('Packaging the locked Electron runtime and ASAR application.');
  const built = await packager({ dir: source, out: path.join(stage, 'output'), tmpdir: path.join(stage, 'temporary'), name: 'DevFlow', executableName: 'DevFlow',
    appVersion: metadata.version, electronVersion, platform: 'win32', arch: 'x64', asar: true, prune: false,
    electronZipDir,
    download: { checksums: { [archiveName]: archiveSha256 } },
    icon: path.join(desktop, 'public/assets/devflow.ico'), extraResource: [resources],
    win32metadata: { CompanyName: 'DevFlow', ProductName: 'DevFlow', FileDescription: 'DevFlow Desktop' } });
  if (built.length !== 1) throw new Error('Expected one Windows application');
  console.log('Hashing the complete application payload.');
  const files = await inventory(built[0]);
  const payloadSha256 = createHash('sha256').update(JSON.stringify(files)).digest('hex');
  const manifest = { owner: 'devflow-windows-package', format: 1, version: metadata.version, platform: 'win32', arch: 'x64',
    electron_version: electronVersion, electron_archive_sha256: archiveSha256, signing: 'unsigned', backend,
    npm_lock_sha256: await hash(path.join(desktop, 'package-lock.json')),
    payload_sha256: payloadSha256, files };
  await writeFile(path.join(built[0], 'package-manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`);
  await verifyWindowsPackage(built[0], { expectedPayloadSha256: payloadSha256 });
  await mkdir(output, { recursive: true });
  if ((await lstat(output)).isSymbolicLink() || await realpath(output) !== output) throw new Error('Invalid package output directory');
  const destination = path.join(output, `DevFlow-${metadata.version}-${payloadSha256.slice(0, 12)}-win32-x64`);
  await rename(built[0], destination);
  console.log(JSON.stringify({ directory: destination, executable: path.join(destination, 'DevFlow.exe'),
    payload_sha256: payloadSha256, signing: manifest.signing, files: files.length }));
} finally {
  const actual = await realpath(stage);
  if (path.dirname(actual) !== desktop || !path.basename(actual).startsWith('.package-stage-')) throw new Error('Invalid staging cleanup path');
  await rm(actual, { recursive: true, force: true, maxRetries: 3, retryDelay: 200 });
}
