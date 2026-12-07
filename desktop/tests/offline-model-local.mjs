import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { OfflineModelSelection, verifyOfflineModel } from '../dist/electron/main/offlineModel.js';
import { offlineModelBytes, offlineModelSource } from '../dist/electron/main/offlineModel.generated.js';

const selected = process.argv[2];
if (process.argv.length !== 3 || !selected || !path.isAbsolute(selected)) throw new Error('An explicit existing model directory is required; this test never downloads');
const desktop = path.dirname(path.dirname(fileURLToPath(import.meta.url))), root = path.dirname(desktop);
const started = performance.now(), progress = [];
const verified = await verifyOfflineModel(selected, { progress: (value) => progress.push(value) });
assert.equal(verified.bytes, offlineModelBytes); assert.equal(verified.files, 6);
assert.equal(verified.manifestSha256, offlineModelSource.sha256);
assert.equal(progress.at(-1).checkedBytes, offlineModelBytes); assert.equal(progress.at(-1).completedFiles, 6);
assert.ok(progress.every((value, index) => index === 0 || value.checkedBytes >= progress[index - 1].checkedBytes));
const owner = new OfflineModelSelection();
try {
  const result = await owner.select(async () => ({ canceled: false, filePaths: [path.join(verified.directory, 'model_optimized.onnx')] }), () => true);
  assert.equal(result.errorCode, null); assert.equal(result.selection.directory, verified.directory);
  assert.equal(result.selection.bytes, offlineModelBytes);
  const original = result.selection;
  const failed = await owner.select(async () => ({ canceled: false, filePaths: [path.join(verified.directory, 'config.json')] }), () => true);
  assert.equal(failed.errorCode, 'OFFLINE_MODEL_INVALID_SELECTION'); assert.equal(failed.selection, original);
} finally { await owner.close(); }
const python = process.env.DEVFLOW_MODEL_PYTHON ?? path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const script = 'from pathlib import Path\nimport sys\nfrom devflow.tools.local_embeddings import locked_model\nwith locked_model(Path(sys.argv[1])):\n print("Backend locked model verified")\n';
const result = execFileSync(python, ['-c', script, verified.directory], { cwd: root, encoding: 'utf8', windowsHide: true,
  env: { ...process.env, PYTHONPATH: path.join(root, 'backend/src'), PYTHONUTF8: '1', PYTHONDONTWRITEBYTECODE: '1' }, timeout: 30_000 });
assert.equal(result.trim(), 'Backend locked model verified');
console.log(JSON.stringify({ bytes: verified.bytes, files: verified.files, directoryAndWeightInputsVerified: true,
  backendLockedVerification: true, network: false, inference: false, durationMs: Math.round(performance.now() - started) }));
