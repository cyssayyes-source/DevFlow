import type { GenerationDocuments, GenerationModelProfile, PrepareRequest, PreparedGeneration } from './generationDocuments.js';
import type { CreateAutomaticHistoryRunRequest, CreateLogicalRunRequest } from './logicalRunDocuments.js';

type LogicalGenerationSelection =
  | { readonly contract_version: 'desktop-generation.v2'; readonly request: CreateLogicalRunRequest }
  | { readonly contract_version: 'desktop-generation.v3'; readonly request: CreateAutomaticHistoryRunRequest };

export type LogicalPrepareRequest = Omit<PrepareRequest, 'request'> & LogicalGenerationSelection;

export type LogicalPreparedGeneration = Omit<PreparedGeneration, 'request' | 'model_profile' | 'execution_mode'>
  & LogicalGenerationSelection & {
  readonly execution_mode: 'controlled_local';
  readonly model_profile: GenerationModelProfile & { readonly adapter_version: 'langchain_attempt_v1' };
};

export interface LogicalGenerationDocuments extends Omit<GenerationDocuments, 'PrepareRequest' | 'PreparedGeneration'> {
  readonly PrepareRequest: LogicalPrepareRequest;
  readonly PreparedGeneration: LogicalPreparedGeneration;
}
