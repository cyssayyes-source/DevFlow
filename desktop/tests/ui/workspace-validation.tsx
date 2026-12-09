import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { WorkspaceValidationSettings } from '../../src/renderer/features/workbench/WorkspaceValidationSettings';
import type { WorkspaceValidationBridge, WorkspaceValidationRecord, WorkspaceValidationRequest } from '../../src/shared/workspaceValidation';
import i18n from '../../src/renderer/i18n';
import '../../src/renderer/styles.css';
import '../../src/renderer/features/workbench/Workbench.css';

let record: WorkspaceValidationRecord | null = null;
let uncertain = true;
const calls: WorkspaceValidationRequest[] = [];
const bridge: WorkspaceValidationBridge = {
  getWorkspaceValidation: async () => ({ ok: true, workspaceId: 'workspace_one', record }),
  saveWorkspaceValidation: async (request) => {
    calls.push(structuredClone(request));
    if (uncertain) { uncertain = false; return { ok: false, code: 'VALIDATION_TIMEOUT', uncertain: true }; }
    record = { workspace_id: request.workspaceId, version: (request.expectedVersion ?? 0) + 1,
      sha256: 'a'.repeat(64), scopes: request.scopes, created_at: new Date().toISOString() };
    return { ok: true, workspaceId: request.workspaceId, record };
  },
};
Object.assign(window, { validationFixture: { calls } });
await i18n.changeLanguage('zh');
document.body.classList.add('wb-shell');
createRoot(document.getElementById('root')!).render(<StrictMode><WorkspaceValidationSettings workspaceId="workspace_one"
  workspaceName="DevFlow" bridge={bridge} onClose={() => {}} /></StrictMode>);
