import { execFile } from 'node:child_process';
import path from 'node:path';
import { promisify } from 'node:util';

const execute = promisify(execFile);

/** Build relocatable bytecode; Python still checks each source hash at import. */
export async function compileBackend(executable, runtime) {
  await execute(executable, ['-I', '-B', '-m', 'compileall', '-q', '-f',
    '--invalidation-mode', 'checked-hash', '-s', runtime,
    path.join(runtime, 'python/Lib'), path.join(runtime, 'application')],
  { cwd: runtime, windowsHide: true, timeout: 120_000, maxBuffer: 4 * 1024 * 1024, encoding: 'utf8' });
}
