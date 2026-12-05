import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { RunFactsPanel } from '../../src/renderer/features/workbench/RunFactsPanel';
import type { RunStoreState } from '../../src/shared/runProjection';
import type { RunPageBridge, RunPageRequest } from '../../src/shared/runPages';
import i18n from '../../src/renderer/i18n';
import mark from '../../src/renderer/assets/devflow-mark.svg';
import '../../src/renderer/styles.css';
import '../../src/renderer/features/workbench/Workbench.css';
import './human-interaction.css';

const fixtures = await fetch('/__run-facts').then((response) => response.json());
const requests: RunPageRequest[] = [];
const pageBridge: RunPageBridge = { readRunPage: async (request) => {
  requests.push(request);
  if (request.collection === 'inputs') return { ok: true, value: { runId: request.runId, version: request.version,
    sequence: request.sequence, collection: 'inputs', page: request.direction === 'first' ? 0 : request.page + 1,
    hasMore: request.direction === 'first', items: request.direction === 'first' ? fixtures.inputHistory.snapshot.inputs.items : fixtures.lastInputs } };
  if (request.collection !== 'tools') return { ok: false, code: 'RUN_PAGE_UNAVAILABLE' };
  return { ok: true, value: { runId: request.runId, version: request.version, sequence: request.sequence, collection: 'tools',
    page: request.direction === 'first' ? 0 : request.page + 1, hasMore: request.direction === 'first',
    items: request.direction === 'first' ? fixtures.active.snapshot.tools : fixtures.lastTools } };
} };
await i18n.changeLanguage('en');
function Preview() {
  const [state, setState] = useState<RunStoreState | null>(fixtures.active);
  Object.assign(window, { runFactsPreview: { fixtures, requests, setState, language: (locale: string) => i18n.changeLanguage(locale) } });
  return <main className="hitl-preview"><header className="hitl-preview-brand"><img src={mark} alt="" /><h1>DevFlow</h1></header>
    <RunFactsPanel state={state} pageBridge={pageBridge} /></main>;
}
createRoot(document.getElementById('root')!).render(<StrictMode><Preview /></StrictMode>);
