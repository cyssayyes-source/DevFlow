import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { Workbench } from '../../src/renderer/features/workbench/Workbench';
import { initialData } from '../../src/renderer/features/workbench/fixtures';
import i18n from '../../src/renderer/i18n';
import type { SessionView, WorkspaceView } from '../../src/shared/workbench';
import '../../src/renderer/styles.css';

const initial = structuredClone(initialData);
initial.settings.locale = 'en';
if (!localStorage.getItem('devflow.workbench.v1')) localStorage.setItem('devflow.workbench.v1', JSON.stringify(initial));
const workspace: WorkspaceView = { id: 'workspace_saved', name: 'Registered Project', canonical_root: 'C:\\projects\\registered', created_at: '2026-12-07T00:00:00Z' };
const saved: SessionView = { id: 'session_saved', workspace_id: workspace.id, title: 'Saved session', created_at: '2026-12-07T00:00:00Z', archived_at: null, current_run: null };
const sessions = [saved];
const calls: { operation: string; request: unknown }[] = [];
let outcome = 'unknown';
Object.assign(window, { workbenchPreview: { calls, setOutcome: (value: string) => { outcome = value; } }, devflowDesktop: {
  getBackendStatus: async () => ({ phase: 'ready', health: null, capabilities: ['workbench.read', 'workbench.create'], code: null, backendExit: null, shutdown: null }),
  listWorkspaces: async () => ({ ok: true, page: { items: [workspace], next_cursor: null } }),
  listSessions: async () => ({ ok: true, page: { items: sessions, next_cursor: null } }),
  selectWorkspaceDirectory: async () => ({ name: 'Selected Project', path: 'C:\\projects\\selected', selectionId: 'native_selection' }),
  cancelWorkspaceDirectory: async () => undefined,
  createWorkspace: async (request: unknown) => { calls.push({ operation: 'createWorkspace', request }); return { outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' }; },
  createSession: async (request: { title: string }) => {
    calls.push({ operation: 'createSession', request });
    if (outcome !== 'accepted') return { outcome, code: 'WORKBENCH_OUTCOME_UNKNOWN' };
    const value = { ...saved, id: 'session_created', title: request.title }; sessions.push(value);
    return { outcome: 'accepted', value };
  },
} });
await i18n.changeLanguage('en');
createRoot(document.getElementById('root')!).render(<StrictMode><Workbench /></StrictMode>);
