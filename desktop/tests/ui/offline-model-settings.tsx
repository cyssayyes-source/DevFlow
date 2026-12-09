import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { SettingsPage } from '../../src/renderer/features/workbench/SettingsPage';
import { initialData } from '../../src/renderer/features/workbench/fixtures';
import type { OfflineModelView } from '../../src/shared/offlineModel';
import i18n from '../../src/renderer/i18n';
import '../../src/renderer/styles.css';
import '../../src/renderer/features/workbench/Workbench.css';

let state: OfflineModelView = { revision: 1, phase: 'idle', operationId: null, selection: null,
  model: { name: 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2', revision: 'fixed', manifestSha256: 'a'.repeat(64), downloadSizeBytes: 252139978, files: 6 },
  progress: null, errorCode: null, runtimeAvailable: false,
  backend: { connected: true, enabled: false, modelReady: false, modelSelected: false, settingsRevision: 0, errorCode: null } };
let release: (() => void) | undefined;
const calls: string[] = [];
const update = (patch: Partial<OfflineModelView>) => { state = { ...state, ...patch, revision: state.revision + 1 }; };
const result = () => ({ ok: true, state: structuredClone(state) });
Object.assign(window, { offlineFixture: { calls, update, finish: () => release?.() }, devflowDesktop: {
  getOfflineModelState: async () => result(),
  selectOfflineModel: async (kind: string) => {
    calls.push(kind); update({ phase: 'checking', operationId: 'original-operation', errorCode: null,
      progress: { checkedBytes: 126069989, totalBytes: 252139978, completedFiles: 2, totalFiles: 6, file: 'model_optimized.onnx' } });
    await new Promise<void>((resolve) => { release = resolve; });
    if (!state.errorCode) update({ selection: { id: 'saved', directory: 'C:\\models\\very-long-original-directory-name\\paraphrase-multilingual-MiniLM-L12-v2',
      verifiedAt: new Date().toISOString(), verification: 'verified' } });
    update({ phase: 'idle', operationId: null }); return result();
  },
  cancelOfflineModelOperation: async (id: string) => { calls.push(`cancel:${id}`); update({ errorCode: 'OFFLINE_MODEL_CANCELLED' }); release?.(); return result(); },
  verifyOfflineModelSelection: async () => { calls.push('verify'); update({ selection: { ...state.selection!, verification: 'verified' } }); return result(); },
  forgetOfflineModelSelection: async () => { calls.push('forget'); update({ selection: null, errorCode: null,
    runtimeAvailable: false, backend: { ...state.backend, enabled: false, modelReady: false } }); return result(); },
  setOfflineModelEnabled: async (enabled: boolean) => {
    calls.push(`enabled:${enabled}`); update({ runtimeAvailable: enabled && Boolean(state.selection),
      backend: { ...state.backend, enabled, modelReady: enabled && Boolean(state.selection), modelSelected: Boolean(state.selection),
        settingsRevision: state.backend.settingsRevision! + 1 } }); return result();
  },
  downloadOfflineModel: async (manifest: string) => {
    calls.push(`download:${manifest}`); update({ phase: 'downloading', operationId: 'download-operation', errorCode: null,
      progress: { checkedBytes: 126069989, totalBytes: 252139978, completedFiles: 1, totalFiles: 6, file: 'model_optimized.onnx' } });
    await new Promise<void>((resolve) => { release = resolve; });
    update({ phase: 'idle', operationId: null, errorCode: state.errorCode ?? 'OFFLINE_MODEL_DOWNLOAD_FAILED' }); return result();
  },
} });
await i18n.changeLanguage('en');
document.body.classList.add('wb-shell');
createRoot(document.getElementById('root')!).render(<StrictMode><SettingsPage settings={initialData.settings} workspaces={[]} section="tools"
  onSectionChange={() => {}} onSave={() => {}} onBack={() => {}} /></StrictMode>);
