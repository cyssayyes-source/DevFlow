import type { GenerationBudget, GenerationStatus } from './generationDocuments.js';
import type { ProfileRecord } from './profileDocuments.js';
import type { GenerationCredentialSource } from './generationCredentials.js';

export interface GenerationProfileProposal {
  readonly requestId: string;
  readonly configId: string;
  readonly expectedVersion: number | null;
  readonly providerId: 'openai' | 'deepseek';
  readonly endpoint: string;
  readonly modelId: string;
  readonly credential: GenerationCredentialSource;
  readonly thinking: boolean;
  readonly streaming: boolean;
}
export interface GenerationModelSelection extends Omit<GenerationProfileProposal, 'requestId' | 'configId' | 'expectedVersion'> {
  readonly providerConfigId: string;
}
export interface GenerationProfileInspection {
  readonly proposal: Omit<GenerationProfileProposal, 'requestId' | 'expectedVersion'>;
  readonly current: ProfileRecord | null;
  readonly selectionMode: 'registered_only' | 'current_on_prepare';
}
export interface LegacyGenerationPrepareInput {
  readonly requestId: string;
  readonly selectionId: string;
  readonly configId: string;
  readonly text: string;
  readonly budget: GenerationBudget;
  readonly sourceMessageIds?: readonly string[];
}
export interface GenerationPrepareInput extends Omit<LegacyGenerationPrepareInput, 'budget' | 'sourceMessageIds'> {
  readonly maxLoops: number;
}
export interface GenerationProfileView {
  readonly record: ProfileRecord;
  readonly credential: GenerationCredentialSource;
}
export interface GenerationAttemptView {
  readonly requestId: string;
  readonly handle: string;
  readonly workspaceId: string;
  readonly sessionId: string;
  readonly outcome: 'prepared' | 'cancelled' | 'not_sent' | 'unknown' | 'observed';
  readonly status: GenerationStatus | null;
}
export interface GenerationProfileMutationView {
  readonly requestId: string;
  readonly handle: string;
  readonly configId: string;
  readonly outcome: 'observed' | 'rejected' | 'unknown';
  readonly code: string | null;
}
export interface NativeGenerationState {
  readonly profiles: readonly GenerationProfileView[];
  readonly mutations: readonly GenerationProfileMutationView[];
  readonly attempts: readonly GenerationAttemptView[];
}
export type GenerationReply<T> = { readonly ok: true; readonly value: T }
  | { readonly ok: false; readonly code: string };
export interface NativeGenerationBridge {
  getGenerationState(): Promise<GenerationReply<NativeGenerationState>>;
  invalidateGenerationSelection(): Promise<GenerationReply<null>>;
  inspectGenerationProfile(request: GenerationModelSelection): Promise<GenerationReply<GenerationProfileInspection>>;
  selectGenerationWorkspace(request: { readonly workspaceId: string; readonly sessionId: string }): Promise<GenerationReply<{ readonly selectionId: string }>>;
  registerGenerationProfile(request: GenerationProfileProposal): Promise<GenerationReply<GenerationProfileMutationView>>;
  revokeGenerationProfile(request: { readonly requestId: string; readonly configId: string; readonly expectedVersion: number }): Promise<GenerationReply<GenerationProfileMutationView>>;
  resolveGenerationProfile(handle: string): Promise<GenerationReply<GenerationProfileMutationView>>;
  prepareGenerationRun(request: GenerationPrepareInput): Promise<GenerationReply<GenerationAttemptView>>;
  sendGenerationRun(request: GenerationPrepareInput): Promise<GenerationReply<GenerationAttemptView>>;
  confirmGenerationRun(handle: string): Promise<GenerationReply<GenerationAttemptView>>;
  resolveGenerationRun(handle: string): Promise<GenerationReply<GenerationAttemptView>>;
  revokeGenerationRun(request: { readonly handle: string; readonly requestId: string }): Promise<GenerationReply<GenerationAttemptView>>;
}
