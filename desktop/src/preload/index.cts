import { contextBridge, ipcRenderer } from 'electron';
import type { ProviderConnectionBinding, ProviderConnectionRequest, ProviderConnectionResult, ProviderCredentialRequest, ProviderCredentialResult } from '../shared/providerConnection.js';
import type { RunObservationBridge, RunObservationUpdate, ObservationResult } from '../shared/runObservation.js';
import type { RunCommandResult, RunControlBridge } from '../shared/runControl.js';
import type { BackendLifecycleState } from '../shared/backendLifecycle.js';
import type { ProjectionReadRequest, ProjectionReadResult } from '../shared/projectionContent.js';
import type { RunPageRequest, RunPageResult } from '../shared/runPages.js';
import type { ApprovalReviewBridge } from '../shared/approvalReview.js';
import type { WorkspaceDirectorySelection } from '../shared/workspaceDirectory.js';
import type { WorkbenchBridge } from '../shared/workbench.js';
import type { NativeGenerationBridge } from '../shared/nativeGeneration.js';
import type { OfflineModelBridge } from '../shared/offlineModel.js';
import type { WorkspaceValidationBridge } from '../shared/workspaceValidation.js';
import type { MemoryCandidateBridge } from '../shared/memoryCandidates.js';
import type { SkillSourceBridge, SkillSourceRequest } from '../shared/skillSources.js';
import type { AppDialogRequest, AppDialogResult } from '../shared/appDialog.js';

// Sandboxed Electron preloads cannot require local modules. Keep the small bridge inline.
function runObservationBridge(): RunObservationBridge {
  let nextId = 0;
  let active = 0;
  return Object.freeze<RunObservationBridge>({
    retryRunObservation: (selection) => ipcRenderer.invoke('backend:retry-run-observation', selection)
      .catch(() => ({ ok: false as const, code: 'BACKEND_UNAVAILABLE' as const })),
    observeRun(selection, listener) {
      if (typeof listener !== 'function' || active >= 8 || nextId >= Number.MAX_SAFE_INTEGER) {
        throw new Error('INVALID_OBSERVATION');
      }
      const subscriptionId = `run_observer_${++nextId}`;
      let disposed = false;
      let lastDelivery = 0;
      let deadline: ReturnType<typeof setTimeout> | undefined;
      const dispose = () => {
        if (disposed) return;
        disposed = true;
        active -= 1;
        clearTimeout(deadline);
        ipcRenderer.removeListener('backend:run-state', onState);
        ipcRenderer.send('backend:unobserve-run', subscriptionId);
      };
      const notify: Parameters<RunObservationBridge['observeRun']>[1] = (update) => {
        if (!disposed) {
          try { listener(update); }
          catch { dispose(); }
        }
      };
      const onState = (_event: unknown, update: RunObservationUpdate) => {
        if (disposed || update?.subscriptionId !== subscriptionId
          || !Number.isSafeInteger(update.delivery) || update.delivery <= lastDelivery) return;
        lastDelivery = update.delivery;
        if (update.kind === 'error') {
          notify({ kind: 'error', code: update.code });
          dispose();
          return;
        }
        notify({ kind: 'state', state: update.state });
        if (!disposed) ipcRenderer.send('backend:ack-run-state', { subscriptionId, delivery: update.delivery });
      };
      active += 1;
      ipcRenderer.on('backend:run-state', onState);
      deadline = setTimeout(() => { notify({ kind: 'error', code: 'OBSERVATION_TIMEOUT' }); dispose(); }, 15_000);
      void ipcRenderer.invoke('backend:observe-run', { subscriptionId, selection }).then((value: unknown) => {
        clearTimeout(deadline);
        if (disposed) { ipcRenderer.send('backend:unobserve-run', subscriptionId); return; }
        const result = value as ObservationResult;
        if (!result || result.ok !== true) {
          notify({ kind: 'error', code: result?.ok === false ? result.code : 'INVALID_OBSERVATION' });
          dispose();
        }
      }).catch(() => {
        notify({ kind: 'error', code: 'OBSERVATION_FAILED' });
        dispose();
      });
      return dispose;
    },
  });
}

const invokeControl = (channel: string, request: unknown): Promise<RunCommandResult> =>
  ipcRenderer.invoke(channel, request).catch(() => ({ outcome: 'unknown', code: 'COMMAND_CHANNEL_UNAVAILABLE' }));

const runControls = Object.freeze<RunControlBridge>({
  pauseRun: (request) => invokeControl('backend:pause-run', request),
  continueRun: (request) => invokeControl('backend:continue-run', request),
  submitGuidance: (request) => invokeControl('backend:submit-guidance', request),
  answerQuestion: (request) => invokeControl('backend:answer-question', request),
  cancelRun: (request) => invokeControl('backend:cancel-run', request),
  decideApproval: (request) => invokeControl('backend:decide-approval', request),
  recoverRun: (request) => invokeControl('backend:recover-run', request),
  retryRun: (request) => invokeControl('backend:retry-run', request),
});

const workbench = Object.freeze<WorkbenchBridge>({
  listSessionMessages: (query) => ipcRenderer.invoke('conversation:list-messages', query).catch(() => ({ ok: false, code: 'CONVERSATION_READ_FAILED' })),
  getSessionRunSnapshot: (selection) => ipcRenderer.invoke('conversation:get-run', selection).catch(() => ({ ok: false, code: 'CONVERSATION_READ_FAILED' })),
  listWorkspaces: (query) => ipcRenderer.invoke('workbench:list-workspaces', query).catch(() => ({ ok: false, code: 'WORKBENCH_READ_FAILED' })),
  listSessions: (query) => ipcRenderer.invoke('workbench:list-sessions', query).catch(() => ({ ok: false, code: 'WORKBENCH_READ_FAILED' })),
  createWorkspace: (request) => ipcRenderer.invoke('workbench:create-workspace', request).catch(() => ({ outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' })),
  createSession: (request) => ipcRenderer.invoke('workbench:create-session', request).catch(() => ({ outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' })),
});

const generationFailure = () => ({ ok: false as const, code: 'GENERATION_CHANNEL_UNAVAILABLE' });
const generation = Object.freeze<NativeGenerationBridge>({
  getGenerationState: () => ipcRenderer.invoke('generation:state').catch(generationFailure),
  invalidateGenerationSelection: () => ipcRenderer.invoke('generation:invalidate-selection').catch(generationFailure),
  inspectGenerationProfile: (request) => ipcRenderer.invoke('generation:inspect-profile', request).catch(generationFailure),
  selectGenerationWorkspace: (request) => ipcRenderer.invoke('generation:select-workspace', request).catch(generationFailure),
  registerGenerationProfile: (request) => ipcRenderer.invoke('generation:register-profile', request).catch(generationFailure),
  revokeGenerationProfile: (request) => ipcRenderer.invoke('generation:revoke-profile', request).catch(generationFailure),
  resolveGenerationProfile: (handle) => ipcRenderer.invoke('generation:resolve-profile', handle).catch(generationFailure),
  prepareGenerationRun: (request) => ipcRenderer.invoke('generation:prepare-run', request).catch(generationFailure),
  sendGenerationRun: (request) => ipcRenderer.invoke('generation:send-run', request).catch(generationFailure),
  confirmGenerationRun: (handle) => ipcRenderer.invoke('generation:confirm-run', handle).catch(generationFailure),
  resolveGenerationRun: (handle) => ipcRenderer.invoke('generation:resolve-run', handle).catch(generationFailure),
  revokeGenerationRun: (request) => ipcRenderer.invoke('generation:revoke-run', request).catch(generationFailure),
});

const offlineModelFailure = () => ({ ok: false as const, code: 'OFFLINE_MODEL_UNAVAILABLE' });
const workspaceValidation = Object.freeze<WorkspaceValidationBridge>({
  getWorkspaceValidation: (workspaceId) => ipcRenderer.invoke('workspace-validation:get', workspaceId)
    .catch(() => ({ ok: false, code: 'VALIDATION_UNAVAILABLE' })),
  saveWorkspaceValidation: (request) => ipcRenderer.invoke('workspace-validation:save', request)
    .catch(() => ({ ok: false, code: 'VALIDATION_UNAVAILABLE', uncertain: true })),
});
const offlineModel = Object.freeze<OfflineModelBridge>({
  getOfflineModelState: () => ipcRenderer.invoke('offline-model:state').catch(offlineModelFailure),
  selectOfflineModel: (kind) => ipcRenderer.invoke('offline-model:select', kind).catch(offlineModelFailure),
  verifyOfflineModelSelection: () => ipcRenderer.invoke('offline-model:verify').catch(offlineModelFailure),
  cancelOfflineModelOperation: (id) => ipcRenderer.invoke('offline-model:cancel', id).catch(offlineModelFailure),
  forgetOfflineModelSelection: () => ipcRenderer.invoke('offline-model:forget').catch(offlineModelFailure),
  downloadOfflineModel: (manifest) => ipcRenderer.invoke('offline-model:download', manifest).catch(offlineModelFailure),
  setOfflineModelEnabled: (enabled) => ipcRenderer.invoke('offline-model:set-enabled', enabled).catch(offlineModelFailure),
});

contextBridge.exposeInMainWorld('devflowDesktop', Object.freeze({
  onAppDialog: (listener: (request: AppDialogRequest) => void): (() => void) => {
    if (typeof listener !== 'function') throw new Error('INVALID_DIALOG_LISTENER');
    const handler = (_event: unknown, request: AppDialogRequest) => listener(request);
    ipcRenderer.on('app-dialog:request', handler);
    return () => ipcRenderer.removeListener('app-dialog:request', handler);
  },
  onAppDialogCancel: (listener: (id: string) => void): (() => void) => {
    if (typeof listener !== 'function') throw new Error('INVALID_DIALOG_LISTENER');
    const handler = (_event: unknown, id: string) => { if (typeof id === 'string') listener(id); };
    ipcRenderer.on('app-dialog:cancel', handler);
    return () => ipcRenderer.removeListener('app-dialog:cancel', handler);
  },
  onAppDialogResolved: (listener: (id: string) => void): (() => void) => {
    if (typeof listener !== 'function') throw new Error('INVALID_DIALOG_LISTENER');
    const handler = (_event: unknown, id: string) => { if (typeof id === 'string') listener(id); };
    ipcRenderer.on('app-dialog:resolved', handler);
    return () => ipcRenderer.removeListener('app-dialog:resolved', handler);
  },
  respondAppDialog: (id: string, result: AppDialogResult): Promise<boolean> => ipcRenderer.invoke('app-dialog:respond', id, result).catch(() => false),
  listAppDialogDirectory: (requestId: string, path: string): Promise<{ ok: boolean; path?: string; parent?: string | null; entries: readonly { name: string; path: string; kind: 'directory' | 'file' }[] }> =>
    ipcRenderer.invoke('app-dialog:list-directory', requestId, path).catch(() => ({ ok: false, entries: [] })),
  ...workspaceValidation,
  manageMemoryCandidates: (request: Parameters<MemoryCandidateBridge['manageMemoryCandidates']>[0]): ReturnType<MemoryCandidateBridge['manageMemoryCandidates']> =>
    ipcRenderer.invoke('memory-candidates:manage', request).catch(() => ({ ok: false, code: 'MEMORY_UNAVAILABLE', uncertain: true })),
  selectSkillSourceDirectory: (): ReturnType<SkillSourceBridge['selectSkillSourceDirectory']> =>
    ipcRenderer.invoke('skill-sources:select-directory').catch(() => { throw new Error('SKILL_SOURCE_DIRECTORY_SELECTION_FAILED'); }),
  manageSkillSources: (request: SkillSourceRequest): ReturnType<SkillSourceBridge['manageSkillSources']> =>
    ipcRenderer.invoke('skill-sources:manage', request).catch(() => ({ ok: false, code: 'SKILL_SOURCE_UNAVAILABLE' })),
  ...offlineModel,
  ...workbench,
  ...generation,
  ...runObservationBridge(),
  ...runControls,
  readRunPage: (request: RunPageRequest): Promise<RunPageResult> => ipcRenderer.invoke('backend:read-run-page', request)
    .catch(() => ({ ok: false, code: 'RUN_PAGE_UNAVAILABLE' })),
  readProjection: (request: ProjectionReadRequest): Promise<ProjectionReadResult> => ipcRenderer.invoke('backend:read-projection', request)
    .catch(() => ({ ok: false, code: 'PROJECTION_UNAVAILABLE' })),
  readApprovalReview: (request: Parameters<ApprovalReviewBridge['readApprovalReview']>[0]): ReturnType<ApprovalReviewBridge['readApprovalReview']> =>
    ipcRenderer.invoke('backend:read-approval-review', request).catch(() => ({ ok: false, code: 'APPROVAL_REVIEW_UNAVAILABLE' })),
  getBackendStatus: (): Promise<BackendLifecycleState> => ipcRenderer.invoke('backend:status')
    .catch(() => ({ phase: 'unavailable', health: null, capabilities: [], code: 'BACKEND_STATUS_UNAVAILABLE', backendExit: null, shutdown: null })),
  selectWorkspaceDirectory: (): Promise<WorkspaceDirectorySelection | null> =>
    ipcRenderer.invoke('workspace:select-directory').catch(() => { throw new Error('DIRECTORY_SELECTION_FAILED'); }),
  cancelWorkspaceDirectory: (): Promise<void> =>
    ipcRenderer.invoke('workspace:cancel-directory').catch(() => { throw new Error('DIRECTORY_SELECTION_FAILED'); }),
  prepareProviderConnection: (request: ProviderConnectionRequest): Promise<ProviderConnectionBinding> =>
    ipcRenderer.invoke('provider:prepare-connection', request),
  testProviderConnection: (bindingId: string): Promise<ProviderConnectionResult> =>
    ipcRenderer.invoke('provider:test-connection', bindingId),
  cancelProviderConnection: (): Promise<void> => ipcRenderer.invoke('provider:cancel-connection'),
  saveProviderCredential: (request: ProviderCredentialRequest): Promise<ProviderCredentialResult> => ipcRenderer.invoke('provider:save-credential', request),
  removeProviderCredential: (reference: string): Promise<void> => ipcRenderer.invoke('provider:remove-credential', reference),
}));
