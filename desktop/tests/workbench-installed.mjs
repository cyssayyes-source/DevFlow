import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { cp, mkdir, mkdtemp, rm, symlink, unlink } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

// Build an immutable backend beside the current desktop without packaging another owner's work in progress.
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const repository = path.dirname(desktop);
const reference = process.argv[2];
assert.equal(process.platform, 'win32');
assert.ok(process.argv.length === 3 || (process.argv.length === 4 && ['--history', '--checkpoint-preflight', '--artifacts'].includes(process.argv[3])));
assert.match(reference, /^[a-f0-9]{7,40}$/);
const execute = promisify(execFile);
const run = async (command, args, options = {}) => {
  const result = await execute(command, args, { cwd: repository, windowsHide: true, timeout: 180_000,
    maxBuffer: 4 * 1024 * 1024, encoding: 'utf8', ...options });
  if (result.stdout) process.stdout.write(result.stdout);
  return result;
};
const commit = (await execute('git', ['rev-parse', '--verify', `${reference}^{commit}`], { cwd: repository, encoding: 'utf8', windowsHide: true })).stdout.trim();
const temporary = await mkdtemp(path.join(tmpdir(), 'devflow-workbench-installed-'));
const source = path.join(temporary, 'source');
const appDirectory = path.join(source, 'desktop');
const links = [];
try {
  await mkdir(source);
  const archive = path.join(temporary, 'source.tar');
  await run('git', ['archive', '--format=tar', '--output', archive, commit]);
  await run('tar', ['-xf', archive, '-C', source]);
  for (const [link, target] of [[path.join(source, '.venv'), path.join(repository, '.venv')],
    [path.join(appDirectory, 'node_modules'), path.join(desktop, 'node_modules')]]) {
    await symlink(target, link, 'junction');
    links.push(link);
  }
  await run(process.execPath, [path.join(appDirectory, 'scripts/stage-backend.mjs')]);
  await cp(path.join(desktop, 'dist'), path.join(appDirectory, 'dist'), { recursive: true });
  const env = { ...process.env, DEVFLOW_TEST_APPLICATION: appDirectory };
  console.log(`Immutable backend source: ${commit}`);
  if (process.argv[3] === '--checkpoint-preflight') {
    await run(process.execPath, [path.join(desktop, 'tests/checkpoint-preflight.electron.mjs')], { env });
  } else if (process.argv[3] === '--history') {
    await run(process.execPath, [path.join(desktop, 'tests/workbench-history.electron.mjs')], { env });
  } else if (process.argv[3] === '--artifacts') {
    await run(process.execPath, [path.join(desktop, 'tests/workbench-artifacts.electron.mjs')], { env });
  } else {
    await run(process.execPath, [path.join(desktop, 'tests/application-backend.integration.mjs')], { env });
    await run(process.execPath, [path.join(desktop, 'tests/workbench.electron.mjs')], { env });
  }
} catch (error) {
  if (error.stdout) process.stderr.write(error.stdout);
  if (error.stderr) process.stderr.write(error.stderr);
  throw error;
} finally {
  for (const link of links) await unlink(link);
  assert.equal(path.dirname(temporary), path.resolve(tmpdir()));
  assert.ok(path.basename(temporary).startsWith('devflow-workbench-installed-'));
  await rm(temporary, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
