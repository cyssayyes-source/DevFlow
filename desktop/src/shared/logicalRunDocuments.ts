export type LogicalRunModel = {
  readonly model_id: string;
  readonly configuration_ref: string;
} & ({ readonly provider_id: 'openai'; readonly api_profile: 'openai.responses.v1' }
  | { readonly provider_id: 'deepseek'; readonly api_profile: 'deepseek.chat-completions.v1' });

export interface CreateLogicalRunRequest {
  readonly contract_version: 'logical-run.v1';
  readonly text: string;
  readonly execution_mode: 'controlled_local';
  readonly model: LogicalRunModel;
  readonly execution_limits: { readonly mode: 'loop_only.v1'; readonly max_loops: number };
  readonly source_message_ids?: readonly string[];
  readonly history_selection?: 'automatic.v1';
}
