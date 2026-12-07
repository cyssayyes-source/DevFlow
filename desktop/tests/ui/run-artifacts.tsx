import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { RunFactsPanel } from '../../src/renderer/features/workbench/RunFactsPanel';
import type { RunStoreState, ArtifactView } from '../../src/shared/runProjection';
import type { RunPageBridge, RunPageRequest } from '../../src/shared/runPages';
import type { ProjectionContentBridge, ProjectionReadRequest } from '../../src/shared/projectionContent';
import i18n from '../../src/renderer/i18n';
import mark from '../../src/renderer/assets/devflow-mark.svg';
import '../../src/renderer/styles.css';
import '../../src/renderer/features/workbench/Workbench.css';
import './human-interaction.css';

const fixture: { state: RunStoreState; artifacts: ArtifactView[]; text: string } = await fetch('/__artifacts').then((response) => response.json());
const calls: RunPageRequest[] = [];
const reads: ProjectionReadRequest[] = [];
const control = { fail: false, wrongRule: false, delayList: false, delayContent: false,
  finishList: () => {}, finishContent: () => {} };
const pageBridge: RunPageBridge = { readRunPage: async (request) => {
  calls.push(request);
  if (control.delayList) await new Promise<void>((resolve) => { control.finishList = resolve; });
  if (control.fail || request.collection !== 'artifacts') return { ok: false, code: 'RUN_PAGE_FAILED' };
  const first = request.direction === 'first';
  return { ok: true, value: { ...request, collection: 'artifacts', page: first ? 0 : request.page + 1,
    hasMore: first, items: first ? fixture.artifacts.slice(0, 2) : fixture.artifacts.slice(2) } };
} };
const contentBridge: ProjectionContentBridge = { readProjection: async (request) => {
  reads.push(request);
  if (control.delayContent) await new Promise<void>((resolve) => { control.finishContent = resolve; });
  const points = [...fixture.text];
  const text = points.slice(request.offset, request.offset + request.limit).join('');
  const end = request.offset + [...text].length;
  return { ok: true, page: { protocol_version: 1, run_id: request.run_id, artifact_id: request.artifact_id,
    sha256: request.sha256, classification: 'redacted_projection', size_bytes: new TextEncoder().encode(fixture.text).length,
    total_code_points: points.length, offset: request.offset, next_offset: end < points.length ? end : null,
    text, truncated: end < points.length, projection_rule_version: control.wrongRule ? 2 : 1 } };
} };
await i18n.changeLanguage('en');
function Preview() {
  const [state, setState] = useState(fixture.state);
  const [enabled, setEnabled] = useState(false);
  Object.assign(window, { artifactPreview: { control, calls, reads, fixture, setState, setEnabled,
    language: (locale: string) => i18n.changeLanguage(locale) } });
  return <main className="hitl-preview"><header className="hitl-preview-brand"><img src={mark} alt="" /><h1>DevFlow</h1></header>
    <RunFactsPanel state={state} artifactsAvailable={enabled} pageBridge={pageBridge} contentBridge={contentBridge} /></main>;
}
createRoot(document.getElementById('root')!).render(<StrictMode><Preview /></StrictMode>);
