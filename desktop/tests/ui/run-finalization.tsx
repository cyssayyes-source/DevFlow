import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { RunFactsPanel } from '../../src/renderer/features/workbench/RunFactsPanel';
import type { RunStoreState, RunSnapshotView } from '../../src/shared/runProjection';
import type { ProjectionContentBridge } from '../../src/shared/projectionContent';
import i18n from '../../src/renderer/i18n';
import mark from '../../src/renderer/assets/devflow-mark.svg';
import '../../src/renderer/styles.css';
import '../../src/renderer/features/workbench/Workbench.css';
import './human-interaction.css';

const facts = await fetch('/__run-finalization').then((response) => response.json());
const reads: unknown[] = [];
const contentBridge: ProjectionContentBridge = { readProjection: async (request) => {
  reads.push(structuredClone(request));
  const page = facts.pages.find((value: { offset: number; artifact_id: string; sha256: string; run_id: string }) =>
    value.offset === request.offset && value.artifact_id === request.artifact_id && value.sha256 === request.sha256 && value.run_id === request.run_id);
  return page ? { ok: true, page } : { ok: false, code: 'PROJECTION_READ_FAILED' };
} };
const stateFor = (snapshot: RunSnapshotView): RunStoreState => ({ selection: { runId: snapshot.run.id,
  sessionId: snapshot.run.session_id, workspaceId: snapshot.run.workspace_id }, snapshot,
  connection: ['succeeded', 'failed', 'cancelled'].includes(snapshot.run.status) ? 'idle' : 'streaming', stale: false, error: null });
await i18n.changeLanguage('en');
function Preview() {
  const [state, setState] = useState(() => stateFor(facts.before));
  const [mounted, setMounted] = useState(true);
  Object.assign(window, { finalizationPreview: { facts, reads, setMounted,
    show: (phase: 'before' | 'accepted' | 'rolled_back' | 'after' | 'reopened') => setState(stateFor(facts[phase])),
    language: (locale: string) => i18n.changeLanguage(locale) } });
  return <main className="hitl-preview"><header className="hitl-preview-brand"><img src={mark} alt="" /><h1>DevFlow</h1><code>{state.selection.runId}</code></header>
    {mounted && <RunFactsPanel state={state} contentBridge={contentBridge} />}</main>;
}
createRoot(document.getElementById('root')!).render(<StrictMode><Preview /></StrictMode>);
