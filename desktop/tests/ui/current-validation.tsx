import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { RunFactsPanel } from '../../src/renderer/features/workbench/RunFactsPanel';
import type { CurrentValidationView, RunStoreState } from '../../src/shared/runProjection';
import type { RunPageBridge, RunPageRequest } from '../../src/shared/runPages';
import type { ProjectionContentBridge, ProjectionReadRequest } from '../../src/shared/projectionContent';
import i18n from '../../src/renderer/i18n';
import mark from '../../src/renderer/assets/devflow-mark.svg';
import '../../src/renderer/styles.css';
import '../../src/renderer/features/workbench/Workbench.css';
import './human-interaction.css';

const fixture: { state: RunStoreState; current: CurrentValidationView; next: CurrentValidationView } = await fetch('/__validation').then((response) => response.json());
const calls: RunPageRequest[] = [];
const reads: ProjectionReadRequest[] = [];
const control = { fail: false, delay: false, empty: false, finish: () => {} };
const pageBridge: RunPageBridge = { readRunPage: async (request) => {
  calls.push(request);
  if (control.delay) await new Promise<void>((resolve) => { control.finish = resolve; });
  if (control.fail || request.collection !== 'currentValidation') return { ok: false, code: 'RUN_PAGE_FAILED' };
  const first = request.direction === 'first';
  const { records, next_cursor, ...applicability } = control.empty ? { ...fixture.current,
    current_validation_status: 'not_run' as const, scope_hash: null, environment_hash: null, reasons: [], records: [], next_cursor: null }
    : first ? fixture.current : fixture.next;
  return { ok: true, value: { ...request, collection: 'currentValidation', page: first ? 0 : request.page + 1,
    hasMore: next_cursor !== null, items: records, applicability } };
} };
const contentBridge: ProjectionContentBridge = { readProjection: async (request) => {
  reads.push(request); throw new Error('Validation result_ref is not a projection grant');
} };
await i18n.changeLanguage('en');
function Preview() {
  const [state, setState] = useState(fixture.state);
  const [enabled, setEnabled] = useState(false);
  Object.assign(window, { validationPreview: { control, calls, reads, fixture, setState, setEnabled,
    language: (locale: string) => i18n.changeLanguage(locale) } });
  return <main className="hitl-preview"><header className="hitl-preview-brand"><img src={mark} alt="" /><h1>DevFlow</h1></header>
    <RunFactsPanel state={state} validationAvailable={enabled} pageBridge={pageBridge} contentBridge={contentBridge} /></main>;
}
createRoot(document.getElementById('root')!).render(<StrictMode><Preview /></StrictMode>);
