import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { FrozenV2BackendContractCodec } from '../dist/electron/main/backend/contractCodec.js';

const root = fileURLToPath(new URL('../../', import.meta.url));
const { http } = JSON.parse(execFileSync(process.env.DEVFLOW_CONTRACT_PYTHON ?? path.join(root, '.venv-contracts',
  process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python'),
  [path.join(root, 'desktop/tests/backend-codec-reference.py'), '--fixtures'], {
    cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONPATH: root, PYTHONUTF8: '1' }, maxBuffer: 16 * 1024 * 1024,
  }));
export const codec = new FrozenV2BackendContractCodec();
export function questionState() {
  const snapshot = structuredClone(http.getRun.response);
  Object.assign(snapshot.run, { status: 'waiting_input', pause_status: 'paused' });
  Object.assign(snapshot.question, { status: 'pending', prompt: 'Confirm the repair scope before continuing.', allow_skip: true,
    response_schema: { type: 'object', additionalProperties: false,
      properties: {
        summary: { type: 'string', title: 'Repair scope', minLength: 1, maxLength: 8192 },
        mode: { type: 'string', title: 'Validation mode', enum: ['Focused tests', 'Full suite'] },
        suites: { type: 'array', title: 'Test suites', minItems: 1, maxItems: 2, uniqueItems: true,
          items: { type: 'string', enum: ['Unit', 'Integration', 'Smoke'] } },
        confirmed: { type: 'boolean', title: 'Include documentation' },
        retries: { type: 'integer', title: 'Retry limit', minimum: 0, maximum: 3 },
        threshold: { type: 'number', title: 'Coverage threshold', minimum: 0, maximum: 100 },
        notes: { type: 'string', title: 'Additional notes', maxLength: 100 },
      }, required: ['summary', 'mode', 'suites', 'confirmed', 'retries', 'threshold'] } });
  snapshot.approval = null;
  codec.validateResponse('getRun', 200, snapshot);
  return { selection: { runId: snapshot.run.id, sessionId: snapshot.run.session_id, workspaceId: snapshot.run.workspace_id },
    snapshot, connection: 'streaming', stale: false, error: null };
}
export function approvalState() {
  const state = questionState();
  const approval = structuredClone(http.decideApproval.response.approval);
  Object.assign(approval, { status: 'pending', decision: null, decided_at: null });
  Object.assign(state.snapshot, { question: null, approval });
  Object.assign(state.snapshot.run, { status: 'waiting_approval', blocking_question_id: null, blocking_approval_id: approval.id });
  codec.validateResponse('getRun', 200, state.snapshot);
  return state;
}
export const validDraft = { summary: 'Fix input parsing', mode: 'Focused tests', suites: ['Unit'], confirmed: false, retries: '0', threshold: '87.5' };
export function referenceApprovalState() {
  const state = approvalState();
  state.snapshot.approval.review.arguments_display = { mode: 'reference', content_ref: {
    artifact_id: 'review_projection', sha256: 'a'.repeat(64), size_bytes: 128, classification: 'redacted_projection',
  } };
  codec.validateResponse('getRun', 200, state.snapshot);
  return state;
}
