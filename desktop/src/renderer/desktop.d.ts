import type { ProviderConnectionBinding, ProviderConnectionRequest, ProviderConnectionResult, ProviderCredentialRequest, ProviderCredentialResult } from '../shared/providerConnection';
import type { RunObservationBridge } from '../shared/runObservation';
import type { RunControlBridge } from '../shared/runControl';
import type { BackendLifecycleBridge } from '../shared/backendLifecycle';
import type { ProjectionContentBridge } from '../shared/projectionContent';
import type { RunPageBridge } from '../shared/runPages';
import type { ApprovalReviewBridge } from '../shared/approvalReview';
import type { WorkspaceDirectoryBridge } from '../shared/workspaceDirectory';
import type { WorkbenchBridge } from '../shared/workbench';
import type { NativeGenerationBridge } from '../shared/nativeGeneration';
import type { OfflineModelBridge } from '../shared/offlineModel';
import type { WorkspaceValidationBridge } from '../shared/workspaceValidation';
import type { MemoryCandidateBridge } from '../shared/memoryCandidates';
import type { SkillSourceBridge } from '../shared/skillSources';
import type { AppDialogRequest, AppDialogResult } from '../shared/appDialog';

declare global {
  interface Window {
    devflowDesktop?: RunObservationBridge & RunControlBridge & BackendLifecycleBridge & ProjectionContentBridge & RunPageBridge & ApprovalReviewBridge & WorkspaceDirectoryBridge & WorkbenchBridge & NativeGenerationBridge & OfflineModelBridge & WorkspaceValidationBridge & MemoryCandidateBridge & SkillSourceBridge & {
      onAppDialog: (listener: (request: AppDialogRequest) => void) => () => void;
      onAppDialogCancel: (listener: (id: string) => void) => () => void;
      onAppDialogResolved: (listener: (id: string) => void) => () => void;
      respondAppDialog: (id: string, result: AppDialogResult) => Promise<boolean>;
      listAppDialogDirectory: (requestId: string, path: string) => Promise<{ ok: boolean; path?: string; parent?: string | null; entries: readonly { name: string; path: string; kind: 'directory' | 'file' }[] }>;
      prepareProviderConnection: (request: ProviderConnectionRequest) => Promise<ProviderConnectionBinding>;
      testProviderConnection: (bindingId: string) => Promise<ProviderConnectionResult>;
      cancelProviderConnection: () => Promise<void>;
      saveProviderCredential: (request: ProviderCredentialRequest) => Promise<ProviderCredentialResult>;
      removeProviderCredential: (reference: string) => Promise<void>;
    };
  }
}
