import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { Workbench } from '../../src/renderer/features/workbench/Workbench';
import { initialData } from '../../src/renderer/features/workbench/fixtures';
import type { RunControlBridge, RunCommandResult } from '../../src/shared/runControl';
import type { RunStoreState } from '../../src/shared/runProjection';
import type { RunObservation } from '../../src/shared/runObservation';
import i18n from '../../src/renderer/i18n';
import '../../src/renderer/styles.css';

const fixture = await fetch('/__controls').then((response) => response.json());
const initial = structuredClone(initialData);
initial.settings.locale = 'en';
localStorage.setItem('devflow.workbench.v1', JSON.stringify(initial));
const states: Record<string, RunStoreState> = fixture.states;
const calls: { operation: string; request: unknown }[] = [];
const observers = new Set<{ runId: string; callback: (update: RunObservation) => void }>();
const control = { enabled: fixture.controlsEnabled === true, recovery: false, phase: 'ready', review: false, delay: false, finish: () => {}, result: 'unknown' };
const send = async (operation: string, request: unknown): Promise<RunCommandResult> => {
  calls.push({ operation, request: structuredClone(request) });
  if (control.delay) await new Promise<void>((resolve) => { control.finish = resolve; });
  return fetch('/__command', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ operation, request }) }).then((response) => response.json());
};
const controls: RunControlBridge = {
  pauseRun: (request) => send('pauseRun', request), continueRun: (request) => send('continueRun', request),
  submitGuidance: (request) => send('submitGuidance', request), cancelRun: (request) => send('cancelRun', request),
  recoverRun: (request) => send('recoverRun', request), retryRun: (request) => send('retryRun', request),
  answerQuestion: (request) => send('answerQuestion', request), decideApproval: (request) => send('decideApproval', request),
};
const find = (runId: string) => Object.values(states).find((state) => state.selection.runId === runId)!;
Object.assign(window, { workbenchControls: { calls, control, states, publish: (name: string, stale = false) => {
  const state = states[name];
  for (const observer of observers) if (observer.runId === state.selection.runId) observer.callback({ kind: 'state', state: { ...state, stale } });
}, failObservation: () => { for (const observer of observers) observer.callback({ kind: 'error', code: 'OBSERVATION_UNAVAILABLE' }); } },
devflowDesktop: {
  ...controls,
  getBackendStatus: async () => ({ phase: control.phase, health: control.phase === 'ready' ? 'healthy' : 'storage_fault',
    capabilities: ['workbench.read', 'workbench.create', 'run.observe', ...(control.enabled ? ['run.control'] : []),
      ...(control.recovery ? ['run.recover'] : [])], code: null, backendExit: null, shutdown: null }),
  listWorkspaces: async () => ({ ok: true, page: { items: [fixture.workspace], next_cursor: null } }),
  listSessions: async () => ({ ok: true, page: { items: fixture.sessions, next_cursor: null } }),
  observeRun: (selection: { runId: string }, callback: (update: RunObservation) => void) => {
    const observer = { runId: selection.runId, callback }; observers.add(observer);
    queueMicrotask(() => { if (observers.has(observer)) callback({ kind: 'state', state: find(selection.runId) }); });
    return () => { observers.delete(observer); };
  },
  readRunPage: async () => ({ ok: false, code: 'RUN_PAGE_END' }),
  readApprovalReview: async (request: unknown) => control.review
    ? { ok: true, request, document: fixture.display } : { ok: false, code: 'APPROVAL_REVIEW_FAILED' },
} });
await i18n.changeLanguage('en');
createRoot(document.getElementById('root')!).render(<StrictMode><Workbench /></StrictMode>);
