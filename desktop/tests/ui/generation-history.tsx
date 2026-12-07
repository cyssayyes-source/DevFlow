import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { Workbench } from '../../src/renderer/features/workbench/Workbench';
import { initialData } from '../../src/renderer/features/workbench/fixtures';
import type { RunObservation } from '../../src/shared/runObservation';
import i18n from '../../src/renderer/i18n';
import '../../src/renderer/styles.css';

const fixture = await fetch('/__fixture').then((response) => response.json());
const initial = structuredClone(initialData);
initial.settings.locale = 'en';
localStorage.setItem('devflow.workbench.v1', JSON.stringify(initial));
const calls: { operation: string; value?: unknown }[] = [];
const control = { available: true };
const forbidden = (operation: string) => async () => {
  calls.push({ operation }); throw new Error(`Unexpected mutation: ${operation}`);
};
Object.assign(window, { generationHistoryFixture: { calls, control }, devflowDesktop: {
  getBackendStatus: async () => ({ phase: 'ready', health: 'healthy', backendExit: null, code: null, shutdown: null,
    capabilities: ['workbench.read', 'run.observe', ...(control.available ? ['desktop-profiles.v2', 'desktop-generation.v2'] : [])] }),
  listWorkspaces: async () => ({ ok: true, page: { items: [fixture.workspace], next_cursor: null } }),
  listSessions: async () => ({ ok: true, page: { items: fixture.sessions, next_cursor: null } }),
  getGenerationState: () => fetch('/__history').then((response) => response.json()),
  resolveGenerationRun: (handle: string) => {
    calls.push({ operation: 'resolve', value: handle });
    return fetch('/__resolve', { method: 'POST', body: JSON.stringify({ handle }) }).then((response) => response.json());
  },
  observeRun: (selection: { runId: string }, callback: (value: RunObservation) => void) => {
    calls.push({ operation: 'observe', value: structuredClone(selection) });
    let active = true;
    queueMicrotask(() => { if (active) callback({ kind: 'state', state: fixture.states[selection.runId] }); });
    return () => { active = false; };
  },
  readRunPage: async () => ({ ok: false, code: 'RUN_PAGE_END' }),
  sendGenerationRun: forbidden('send'), prepareGenerationRun: forbidden('prepare'),
  confirmGenerationRun: forbidden('confirm'), revokeGenerationRun: forbidden('revoke'),
  invalidateGenerationSelection: async () => ({ ok: true, value: null }),
  registerGenerationProfile: forbidden('register'), saveProviderCredential: forbidden('credential'),
} });
await i18n.changeLanguage('en');
createRoot(document.getElementById('root')!).render(<StrictMode><Workbench /></StrictMode>);
