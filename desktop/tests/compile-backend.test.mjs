import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdir, mkdtemp, readFile, readdir, rename, rm, stat, utimes, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import test from 'node:test';
import { compileBackend } from '../scripts/compile-backend.mjs';

const execute = promisify(execFile);
const desktop = path.resolve(fileURLToPath(new URL('../', import.meta.url)));
const environmentPython = path.join(desktop, '../.venv/Scripts/python.exe');
const python = (await execute(environmentPython, ['-I', '-c', 'import sys; print(sys._base_executable)'],
  { windowsHide: true, encoding: 'utf8' })).stdout.trim();
const digest = (bytes) => createHash('sha256').update(bytes).digest('hex');

async function fixture(t) {
  const directory = await mkdtemp(path.join(tmpdir(), 'devflow-bytecode-'));
  t.after(async () => {
    assert.equal(path.dirname(directory), path.resolve(tmpdir()));
    assert.ok(path.basename(directory).startsWith('devflow-bytecode-'));
    await rm(directory, { recursive: true, force: true });
  });
  const runtime = path.join(directory, 'staged runtime');
  await mkdir(path.join(runtime, 'python/Lib'), { recursive: true });
  await mkdir(path.join(runtime, 'application'), { recursive: true });
  await writeFile(path.join(runtime, 'python/Lib/library_probe.py'), 'VALUE = 7\n');
  await writeFile(path.join(runtime, 'application/application_probe.py'), 'VALUE = 11\n');
  return { directory, runtime };
}

async function inventory(root) {
  const result = {};
  for (const relative of await readdir(root, { recursive: true, withFileTypes: true })) {
    if (relative.isFile()) {
      const file = path.join(relative.parentPath, relative.name);
      result[path.relative(root, file)] = digest(await readFile(file));
    }
  }
  return result;
}

const inspect = String.raw`
import importlib.util, json, marshal, pathlib, sys
root = pathlib.Path(sys.argv[1])
result = []
for relative in ('python/Lib/library_probe.py', 'application/application_probe.py'):
    source = root / relative
    cached = pathlib.Path(importlib.util.cache_from_source(str(source)))
    data = cached.read_bytes()
    result.append({'flags': int.from_bytes(data[4:8], 'little'),
        'hash_matches': data[8:16] == importlib.util.source_hash(source.read_bytes()),
        'filename': marshal.loads(data[16:]).co_filename.replace(chr(92), '/')})
print(json.dumps(result))
`;
const load = String.raw`
import importlib.machinery, json, pathlib, sys
root = pathlib.Path(sys.argv[1])
sys.path[:0] = [str(root / 'application'), str(root / 'python/Lib')]
compiled = []
original = importlib.machinery.SourceFileLoader.source_to_code
def track(self, data, path, *, _optimize=-1):
    if pathlib.Path(path).name in ('application_probe.py', 'library_probe.py'):
        compiled.append(pathlib.Path(path).name)
    return original(self, data, path, _optimize=_optimize)
importlib.machinery.SourceFileLoader.source_to_code = track
import application_probe, library_probe
print(json.dumps({'values': [application_probe.VALUE, library_probe.VALUE], 'compiled': compiled}))
`;

test('builds checked-hash bytecode that survives relocation and remains read-only at import', async (t) => {
  const { directory, runtime } = await fixture(t);
  await compileBackend(python, runtime);
  const checked = JSON.parse((await execute(python, ['-I', '-B', '-c', inspect, runtime],
    { windowsHide: true, encoding: 'utf8' })).stdout);
  assert.deepEqual(checked, [
    { flags: 3, hash_matches: true, filename: 'python/Lib/library_probe.py' },
    { flags: 3, hash_matches: true, filename: 'application/application_probe.py' },
  ]);
  const relocated = path.join(directory, 'installed with spaces \u6d4b\u8bd5');
  await rename(runtime, relocated);
  const original = await inventory(relocated);
  const result = await execute(python, ['-I', '-B', '-c', load, relocated], { windowsHide: true, encoding: 'utf8' });
  assert.deepEqual(JSON.parse(result.stdout), { values: [11, 7], compiled: [] });
  assert.deepEqual(await inventory(relocated), original);

  const source = path.join(relocated, 'application/application_probe.py');
  const before = await stat(source);
  await writeFile(source, 'VALUE = 22\n');
  await utimes(source, before.atime, before.mtime);
  const changed = await inventory(relocated);
  const fresh = await execute(python, ['-I', '-B', '-c', load, relocated], { windowsHide: true, encoding: 'utf8' });
  assert.deepEqual(JSON.parse(fresh.stdout), { values: [22, 7], compiled: ['application_probe.py'] },
    'a stale bytecode hash must not mask changed source');
  assert.deepEqual(await inventory(relocated), changed);
});

test('invalid source fails the build instead of publishing a partial runtime', async (t) => {
  const { runtime } = await fixture(t);
  await writeFile(path.join(runtime, 'application/invalid_probe.py'), 'def invalid(:\n');
  await assert.rejects(compileBackend(python, runtime), (error) => error.code === 1);
});
