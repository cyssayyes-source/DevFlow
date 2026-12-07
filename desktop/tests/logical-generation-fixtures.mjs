import { documents as legacy } from './generation-fixtures.mjs';

export function documents(provider = 'openai') {
  const values = legacy();
  for (const kind of ['PrepareRequest', 'PreparedGeneration']) {
    const value = values[kind];
    value.contract_version = 'desktop-generation.v2';
    delete value.request.budget;
    Object.assign(value.request, { contract_version: 'logical-run.v1', execution_limits: { mode: 'loop_only.v1', max_loops: 4 } });
    value.request.model.provider_id = provider;
    value.request.model.api_profile = provider === 'openai' ? 'openai.responses.v1' : 'deepseek.chat-completions.v1';
  }
  for (const key of ['provider_binding', 'model_profile']) {
    values.PreparedGeneration[key].provider_id = provider;
    values.PreparedGeneration[key].api_profile = values.PrepareRequest.request.model.api_profile;
  }
  values.PreparedGeneration.model_profile.adapter_version = 'langchain_attempt_v1';
  return values;
}
