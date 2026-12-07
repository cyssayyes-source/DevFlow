import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const root = fileURLToPath(new URL('../../', import.meta.url));
const candidate = path.join(root, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const python = process.env.DEVFLOW_CONTRACT_PYTHON ?? (existsSync(candidate) ? candidate : 'python');
const options = { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1' }, maxBuffer: 16 * 1024 * 1024 };
export const oracle = (argument, cases) => JSON.parse(execFileSync(python,
  [path.join(root, 'desktop/tests/logical-observation-reference.py'), argument],
  { ...options, ...(cases ? { input: JSON.stringify(cases) } : {}) }));
export const fixtures = oracle('--fixtures');
export const frame = (event) => ({ id: `${event.run_id}:${event.seq}`, event: event.type, data: JSON.stringify(event) });
export function snapshot(sequence = 10) {
  const value = structuredClone(fixtures.snapshot);
  value.question = null;
  Object.assign(value.run, { status: 'running', blocking_question_id: null, last_event_seq: sequence });
  Object.assign(value.messages.items[0], { status: 'draft', content: 'A', content_offset: 1 });
  return value;
}
export const selection = (value) => ({ runId: value.run.id, sessionId: value.run.session_id, workspaceId: value.run.workspace_id });
export function accountingEvent(value, sequence = value.run.last_event_seq + 1) {
  return { ...structuredClone(fixtures.accounting), run_id: value.run.id, run_version: value.run.version,
    seq: sequence, payload: structuredClone(value.accounting) };
}
export function delta(value, sequence = value.run.last_event_seq + 1) {
  const message = value.messages.items[0], event = structuredClone(fixtures.events['message.delta']);
  Object.assign(event, { run_id: value.run.id, seq: sequence, run_version: value.run.version });
  Object.assign(event.payload, { message_id: message.id, message_version: message.version + 1,
    start_offset: message.content_offset, end_offset: message.content_offset + 1, text: 'B' });
  for (const key of ['context_revision', 'based_input_seq', 'source_model_step_id', 'source_attempt_id',
    'source_input_entry_id', 'usage_class', 'superseded_reason']) event.payload[key] = message[key];
  return event;
}
