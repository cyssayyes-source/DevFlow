import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { HumanInteractionPanel } from '../../src/renderer/features/workbench/HumanInteractionPanel';
import { HumanInteractionModel } from '../../src/renderer/features/workbench/humanInteractionModel';
import type { RunStoreState } from '../../src/shared/runProjection';
import type { RunCommandResult } from '../../src/shared/runControl';
import type { ProjectionContentBridge } from '../../src/shared/projectionContent';
import type { ApprovalReviewBridge } from '../../src/shared/approvalReview';
import i18n from '../../src/renderer/i18n';
import mark from '../../src/renderer/assets/devflow-mark.svg';
import '../../src/renderer/styles.css';
import '../../src/renderer/features/workbench/Workbench.css';
import './human-interaction.css';

const fixtures = await fetch('/__hitl-fixtures').then((response) => response.json());
let outcome: RunCommandResult = { outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' };
const calls: unknown[] = [];
let reviewFailure = true;
const send = async (request: unknown): Promise<RunCommandResult> => { calls.push(structuredClone(request)); return structuredClone(outcome); };
const model = new HumanInteractionModel({ answerQuestion: send, decideApproval: send });
const contentBridge: ProjectionContentBridge = { readProjection: async (request) => {
  const reference = fixtures.reference.snapshot.approval.review.arguments_display.content_ref;
  if (request.run_id !== fixtures.reference.selection.runId || request.artifact_id !== reference.artifact_id || request.sha256 !== reference.sha256) {
    return { ok: false, code: 'PROJECTION_READ_FAILED' };
  }
  const points = [...fixtures.projectionText] as string[];
  const text = points.slice(request.offset, request.offset + request.limit).join('');
  const end = request.offset + [...text].length;
  return { ok: true, page: { ...reference, protocol_version: 1, run_id: request.run_id, offset: request.offset,
    next_offset: end < points.length ? end : null, total_code_points: points.length, text, truncated: end < points.length, projection_rule_version: 1 } };
} };
const reviewBridge: ApprovalReviewBridge = { readApprovalReview: async (request) => {
  await new Promise((resolve) => setTimeout(resolve, 40));
  return reviewFailure ? { ok: false, code: 'APPROVAL_REVIEW_FAILED' }
    : { ok: true, request, document: fixtures.completeDisplay };
} };
await i18n.changeLanguage('en');

function Preview() {
  const [state, setState] = useState<RunStoreState>(fixtures.question);
  const [visible, setVisible] = useState(true);
  const [available, setAvailable] = useState(true);
  const [reviewEnabled, setReviewEnabled] = useState(false);
  Object.assign(window, { hitlPreview: { calls, model, setState, setVisible, setAvailable, fixtures,
    setReviewEnabled, setReviewFailure: (value: boolean) => { reviewFailure = value; },
    setOutcome: (value: RunCommandResult) => { outcome = value; }, language: (value: string) => i18n.changeLanguage(value) } });
  return <main className="hitl-preview"><header className="hitl-preview-brand"><img src={mark} alt="" /><h1>DevFlow</h1><span>Contract Preview</span></header>
    {visible && <HumanInteractionPanel state={state} model={model} controlAvailable={available} contentBridge={contentBridge}
      reviewBridge={reviewEnabled ? reviewBridge : undefined} />}</main>;
}
createRoot(document.getElementById('root')!).render(<StrictMode><Preview /></StrictMode>);
