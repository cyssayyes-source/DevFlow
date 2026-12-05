import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { RunRecoveryPanel } from '../../src/renderer/features/workbench/RunRecoveryPanel';
import { RunActionsModel } from '../../src/renderer/features/workbench/runActionsModel';
import type { RunStoreState } from '../../src/shared/runProjection';
import type { RunCommand, RunCommandResult, RecoveryBody } from '../../src/shared/runControl';
import type { RunPageBridge, RunPageRequest } from '../../src/shared/runPages';
import i18n from '../../src/renderer/i18n';
import mark from '../../src/renderer/assets/devflow-mark.svg';
import '../../src/renderer/styles.css';
import '../../src/renderer/features/workbench/Workbench.css';
import './human-interaction.css';

const fixtures = await fetch('/__run-recovery').then((response) => response.json());
let current: RunStoreState = fixtures.initial;
const calls: { request: RunCommand<RecoveryBody>; result?: RunCommandResult }[] = [];
const pageCalls: RunPageRequest[] = [];
let reply: 'unknown' | 'accepted' | 'rejected' | 'not_sent' = 'unknown';
const unavailable = async (): Promise<RunCommandResult> => ({ outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' });
const model = new RunActionsModel({ pauseRun: unavailable, continueRun: unavailable, cancelRun: unavailable,
  retryRun: unavailable, submitGuidance: unavailable, recoverRun: async (request) => {
  const call: typeof calls[number] = { request: structuredClone(request) }; calls.push(call);
  return call.result = reply === 'accepted' ? { outcome: 'accepted', status: 202, receipt: { ...current.snapshot!.run,
    status: 'recovering', version: current.snapshot!.run.version + 1, last_event_seq: current.snapshot!.run.last_event_seq + 1 } }
    : { outcome: reply, code: reply === 'rejected' ? 'RECOVERY_EVIDENCE_INVALID' : 'COMMAND_OUTCOME_UNKNOWN' };
} });
const bridge: RunPageBridge = { readRunPage: async (request) => {
  pageCalls.push(structuredClone(request));
  const value = request.direction === 'next' ? fixtures.later : { ...fixtures.later, page: 0, hasMore: true, items: fixtures.initial.snapshot.tools };
  return { ok: true, value: { ...value, runId: current.snapshot!.run.id, version: current.snapshot!.run.version,
    sequence: current.snapshot!.run.last_event_seq } };
} };
await i18n.changeLanguage('en');
function Preview() {
  const [state, setState] = useState<RunStoreState>(fixtures.initial);
  const [available, setAvailable] = useState(false);
  const [mounted, setMounted] = useState(true);
  current = state;
  Object.assign(window, { recoveryPreview: { fixtures, calls, pageCalls, model, setState, setAvailable, setMounted,
    setReply: (value: typeof reply) => { reply = value; }, language: (locale: string) => i18n.changeLanguage(locale) } });
  return <main className="hitl-preview"><header className="hitl-preview-brand"><img src={mark} alt="" /><h1>DevFlow</h1><code>{state.selection.runId}</code></header>
    {mounted && <RunRecoveryPanel state={state} model={model} controlAvailable={available} pageBridge={bridge} />}</main>;
}
createRoot(document.getElementById('root')!).render(<StrictMode><Preview /></StrictMode>);
