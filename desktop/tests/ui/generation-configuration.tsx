import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { Workbench } from '../../src/renderer/features/workbench/Workbench';
import { initialData } from '../../src/renderer/features/workbench/fixtures';
import i18n from '../../src/renderer/i18n';
import '../../src/renderer/styles.css';

const fixture = await fetch('/__fixture').then((response) => response.json());
if (!localStorage.getItem('devflow.workbench.v1')) {
  const initial = structuredClone(initialData);
  initial.settings.locale = 'en';
  initial.settings.providers = fixture.providers;
  initial.settings.selectedProviderId = fixture.providers[0].id;
  initial.settings.modelName = 'model_one';
  // Exercise the migration from settings that predate these two options.
  delete (initial.settings as Partial<typeof initial.settings>).generationOptions;
  delete (initial.settings as Partial<typeof initial.settings>).maxLoops;
  localStorage.setItem('devflow.workbench.v1', JSON.stringify(initial));
}
const calls: { operation: string; value?: unknown }[] = [];
const control = { available: true, delay: false, delayRegister: false, registerHeld: false, release: () => {} };
const invoke = async (operation: string, value?: unknown) => {
  calls.push({ operation, value: structuredClone(value) });
  if (control.delay && operation === 'inspect') await new Promise<void>((resolve) => { control.release = resolve; });
  const response = await fetch('/__configuration', { method: 'POST', body: JSON.stringify({ operation, value }) }).then((response) => response.json());
  if (control.delayRegister && operation === 'register') {
    control.registerHeld = true;
    await new Promise<void>((resolve) => { control.release = resolve; });
    control.registerHeld = false;
  }
  return response;
};
const forbidden = (operation: string) => async () => { calls.push({ operation }); throw new Error(`Unexpected ${operation}`); };
Object.assign(window, { generationConfigurationFixture: { calls, control }, devflowDesktop: {
  getBackendStatus: async () => ({ phase: 'ready', health: 'healthy', backendExit: null, code: null, shutdown: null,
    capabilities: ['workbench.read', ...(control.available ? ['desktop-profiles.v2', 'desktop-generation.v2'] : [])] }),
  invalidateGenerationSelection: async () => ({ ok: true, value: null }),
  listWorkspaces: async () => ({ ok: true, page: { items: [fixture.workspace], next_cursor: null } }),
  listSessions: async () => ({ ok: true, page: { items: fixture.sessions, next_cursor: null } }),
  getGenerationState: () => invoke('history'), inspectGenerationProfile: (value: unknown) => invoke('inspect', value),
  registerGenerationProfile: (value: unknown) => invoke('register', value), resolveGenerationProfile: (value: unknown) => invoke('resolve', value),
  sendGenerationRun: forbidden('send'), prepareGenerationRun: forbidden('prepare'), confirmGenerationRun: forbidden('confirm'),
  revokeGenerationRun: forbidden('revoke-run'), revokeGenerationProfile: forbidden('revoke-profile'),
  saveProviderCredential: forbidden('credential'), prepareProviderConnection: forbidden('probe'),
  cancelProviderConnection: async () => {},
} });
await i18n.changeLanguage('en');
createRoot(document.getElementById('root')!).render(<StrictMode><Workbench /></StrictMode>);
