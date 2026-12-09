import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { Workbench } from '../../src/renderer/features/workbench/Workbench';
import { initialData } from '../../src/renderer/features/workbench/fixtures';
import i18n from '../../src/renderer/i18n';
import '../../src/renderer/styles.css';

const fixture = await fetch('/__fixture').then((response) => response.json());
if (!localStorage.getItem('devflow.workbench.v1')) {
  const data = structuredClone(initialData);
  Object.assign(data.settings, { locale: 'en', providers: fixture.providers, selectedProviderId: fixture.providers[0].id,
    modelName: 'model_one', maxLoops: 7, generationOptions: { thinking: false, streaming: true } });
  localStorage.setItem('devflow.workbench.v1', JSON.stringify(data));
}
const calls: { operation: string; value?: unknown }[] = [];
const observers = new Set<() => Promise<void>>();
const control = { mode: 'success', held: false, release: () => {}, refreshRun: () => Promise.all([...observers].map((refresh) => refresh())) };
const invoke = async (operation: string, value?: unknown) => {
  calls.push({ operation, value: structuredClone(value) });
  const reply = await fetch('/__send', { method: 'POST', body: JSON.stringify({ operation, value, mode: control.mode }) }).then((response) => response.json());
  if (operation === 'send' && control.mode === 'held') { control.held = true;
    await new Promise<void>((resolve) => { control.release = resolve; }); control.held = false; }
  return reply;
};
const forbidden = (operation: string) => async () => { calls.push({ operation }); throw new Error(`Unexpected ${operation}`); };
Object.assign(window, { generationSendFixture: { calls, control, language: (value: string) => i18n.changeLanguage(value) }, devflowDesktop: {
  getBackendStatus: async () => ({ phase: 'ready', health: 'healthy', backendExit: null, code: null, shutdown: null,
    capabilities: ['workbench.read', new URLSearchParams(location.search).get('profiles') === 'v2'
      ? 'desktop-profiles.v2' : 'desktop-profiles.v3', 'desktop-generation.v2', 'logical-observation.v1'] }),
  listWorkspaces: async () => ({ ok: true, page: { items: [fixture.workspace], next_cursor: null } }),
  listSessions: (query: unknown) => invoke('sessions', query),
  listSessionMessages: (query: unknown) => invoke('messages', query),
  getSessionRunSnapshot: (selection: unknown) => invoke('run-snapshot', selection),
  getGenerationState: () => invoke('history'), inspectGenerationProfile: (value: unknown) => invoke('inspect', value),
  registerGenerationProfile: (value: unknown) => invoke('register', value), resolveGenerationProfile: forbidden('resolve-profile'),
  invalidateGenerationSelection: () => invoke('invalidate'), selectGenerationWorkspace: (value: unknown) => invoke('select', value),
  sendGenerationRun: (value: unknown) => invoke('send', value), resolveGenerationRun: (value: unknown) => invoke('resolve', value),
  prepareGenerationRun: forbidden('prepare'), confirmGenerationRun: forbidden('confirm'), saveProviderCredential: forbidden('credential'),
  prepareProviderConnection: forbidden('probe'), cancelProviderConnection: async () => {},
  retryRunObservation: async (selection: unknown) => {
    const result = await invoke('retry-observation', selection);
    if (result.ok) await control.refreshRun();
    return result;
  },
  observeRun: (selection: unknown, callback: (value: unknown) => void) => {
    let active = true;
    const refresh = async () => { const result = await invoke('observe', selection); if (active) callback(result); };
    observers.add(refresh); void refresh();
    return () => { active = false; observers.delete(refresh); };
  },
  readRunPage: async () => ({ ok: false, code: 'RUN_PAGE_END' }),
} });
await i18n.changeLanguage('en');
createRoot(document.getElementById('root')!).render(<StrictMode><Workbench /></StrictMode>);
