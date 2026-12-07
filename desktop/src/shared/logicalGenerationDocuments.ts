import type { GenerationDocuments, GenerationModelProfile, PrepareRequest, PreparedGeneration } from './generationDocuments.js';
import type { CreateLogicalRunRequest } from './logicalRunDocuments.js';

export interface LogicalPrepareRequest extends Omit<PrepareRequest, 'request'> {
  readonly contract_version: 'desktop-generation.v2';
  readonly request: CreateLogicalRunRequest;
}

export interface LogicalPreparedGeneration extends Omit<PreparedGeneration, 'request' | 'model_profile' | 'execution_mode'> {
  readonly contract_version: 'desktop-generation.v2';
  readonly request: CreateLogicalRunRequest;
  readonly execution_mode: 'controlled_local';
  readonly model_profile: GenerationModelProfile & { readonly adapter_version: 'langchain_attempt_v1' };
}

export interface LogicalGenerationDocuments extends Omit<GenerationDocuments, 'PrepareRequest' | 'PreparedGeneration'> {
  readonly PrepareRequest: LogicalPrepareRequest;
  readonly PreparedGeneration: LogicalPreparedGeneration;
}
