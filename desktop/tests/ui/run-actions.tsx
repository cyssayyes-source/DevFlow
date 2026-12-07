import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { RunActionsPanel } from '../../src/renderer/features/workbench/RunActionsPanel';
import { RunActionsModel } from '../../src/renderer/features/workbench/runActionsModel';
import type { RunStoreState } from '../../src/shared/runProjection';
import type { RunCommand, RunCommandResult, RunControlBridge } from '../../src/shared/runControl';
import i18n from '../../src/renderer/i18n';
import mark from '../../src/renderer/assets/devflow-mark.svg';
import '../../src/renderer/styles.css';
import '../../src/renderer/features/workbench/Workbench.css';
import './human-interaction.css';

const fixtures = await fetch('/__run-actions').then((response) => response.json());
let current: RunStoreState = fixtures.active;
const calls: { operation: string; request: RunCommand<unknown>; result?: RunCommandResult }[] = [];
let reply: 'unknown' | 'accepted' | 'rejected' | 'not_sent' = 'unknown';
async function send(operation: string, request: RunCommand<unknown>): Promise<RunCommandResult> {
  const call: typeof calls[number] = { operation, request: structuredClone(request) };
  calls.push(call);
  if (reply !== 'accepted') return call.result = { outcome: reply, code: reply === 'rejected' ? 'INPUT_BACKLOG_FULL' : 'COMMAND_OUTCOME_UNKNOWN' };
  const run = { ...current.snapshot!.run, version: current.snapshot!.run.version + 1, last_event_seq: current.snapshot!.run.last_event_seq + 1 };
  if (operation === 'pauseRun') { run.pause_status = 'requested'; run.pause_generation += 1; }
  if (operation === 'continueRun') run.pause_status = 'active';
  if (operation === 'cancelRun') { run.status = 'cancelling'; run.cancel_requested_at = '2026-12-06T00:00:00Z'; }
  if (operation === 'recoverRun') run.status = 'recovering';
  if (operation === 'retryRun') return call.result = { outcome: 'accepted', status: 201, receipt: { ...run,
    id: 'run_generated_retry', status: 'queued', version: 1, last_event_seq: 0, pause_status: 'active', pause_generation: 0,
    retry_of_run_id: request.runId, finished_at: null, result_message_id: null, cancel_requested_at: null } };
  if (operation === 'cancelRun' || operation === 'recoverRun') return call.result = { outcome: 'accepted', status: 202, receipt: run };
  if (operation === 'submitGuidance') {
    run.received_input_seq += 1;
    return call.result = { outcome: 'accepted', status: 202, receipt: { run, input: { id: 'input_received', run_id: run.id,
      input_seq: run.received_input_seq, kind: 'guidance', message_id: 'message_input', received_at: '2026-12-06T00:00:00Z',
      status: 'received', payload_hash: 'a'.repeat(64), text: (request.body as { text: string }).text } } };
  }
  return call.result = { outcome: 'accepted', status: 202, receipt: { run, blocking_reasons: operation === 'pauseRun' ? ['manual_pause'] : [] } };
}
const bridge: Pick<RunControlBridge, 'pauseRun' | 'continueRun' | 'cancelRun' | 'retryRun' | 'recoverRun' | 'submitGuidance'> = {
  pauseRun: (request) => send('pauseRun', request), continueRun: (request) => send('continueRun', request),
  cancelRun: (request) => send('cancelRun', request), retryRun: (request) => send('retryRun', request),
  recoverRun: (request) => send('recoverRun', request), submitGuidance: (request) => send('submitGuidance', request),
};
let counter = 0;
const model = new RunActionsModel(bridge, () => `ui_command_${++counter}`);
await i18n.changeLanguage('en');
function Preview() {
  const [state, setState] = useState<RunStoreState>(fixtures.active);
  const [available, setAvailable] = useState(false);
  const [mounted, setMounted] = useState(true);
  const [showGuidance, setShowGuidance] = useState(true);
  current = state;
  Object.assign(window, { runActionsPreview: { fixtures, calls, model, setState, setAvailable, setMounted, setShowGuidance,
    setReply: (value: typeof reply) => { reply = value; }, language: (locale: string) => i18n.changeLanguage(locale) } });
  return <main className="hitl-preview"><header className="hitl-preview-brand"><img src={mark} alt="" /><h1>DevFlow</h1><code>{state.selection.runId}</code></header>
    {mounted && <RunActionsPanel state={state} model={model} controlAvailable={available} recoveryAvailable={available} showGuidance={showGuidance} />}</main>;
}
createRoot(document.getElementById('root')!).render(<StrictMode><Preview /></StrictMode>);
