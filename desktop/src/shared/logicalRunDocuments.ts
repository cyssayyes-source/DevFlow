export type LogicalRunModel = {
  readonly model_id: string;
  readonly configuration_ref: string;
} & ({ readonly provider_id: 'openai'; readonly api_profile: 'openai.responses.v1' }
  | { readonly provider_id: 'deepseek'; readonly api_profile: 'deepseek.chat-completions.v1' });

interface LogicalRunFields {
  readonly text: string;
  readonly execution_mode: 'controlled_local';
  readonly model: LogicalRunModel;
  readonly execution_limits: { readonly mode: 'loop_only.v1'; readonly max_loops: number };
}

export interface CreateLogicalRunRequest extends LogicalRunFields {
  readonly contract_version: 'logical-run.v1';
  readonly source_message_ids?: readonly string[];
}

export interface CreateAutomaticHistoryRunRequest extends LogicalRunFields {
  readonly contract_version: 'logical-run.v2';
  readonly history_selection: 'automatic.v1';
}
