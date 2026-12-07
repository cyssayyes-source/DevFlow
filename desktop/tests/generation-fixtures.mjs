export function intent() {
  return { instance_id: 'instance_one', intent_id: 'intent_one', sha256: 'a'.repeat(64), confirmation_scope: 'confirmation_scope' };
}
export function runRequest(provider = 'openai') {
  return { text: 'Read the \u6587\u4ef6.', execution_mode: 'controlled_local',
    model: { provider_id: provider, model_id: 'model_one', configuration_ref: 'config_one',
      api_profile: provider === 'openai' ? 'openai.responses.v1' : 'deepseek.chat-completions.v1' },
    budget: { max_model_attempts: 10, max_attempts_per_step: 2, max_total_tokens: 5000,
      max_output_tokens_per_attempt: 500, max_active_seconds: 60, deadline_seconds: 600, max_graph_steps: 100 },
    source_message_ids: ['message_one'] };
}
export function prepareRequest(provider = 'openai') {
  return { instance_id: 'desktop_instance', session_id: 'session_one', idempotency_key: 'key_one',
    confirmation_scope: 'confirmation_scope', request: runRequest(provider) };
}
export function status() {
  return { instance_id: 'desktop_instance', intent: intent(), state: 'prepared', expired: false, confirmable: true,
    run: null, credential_state: 'absent', authorization: 'unconsumed', confirmation_id: null,
    operation_pending: false, worker_state: 'not_received', execution: 'not_started', error_code: null, observation_id: 1 };
}
export function prepared(provider = 'openai') {
  const original = runRequest(provider);
  return { instance_id: 'desktop_instance', intent: intent(), created_at: '2026-12-07T00:00:00Z',
    expires_at: '2026-12-07T00:05:00Z', idempotency_key: 'key_one', session_id: 'session_one',
    workspace_id: 'workspace_one', canonical_root: 'D:\\projects\\\u5de5\u4f5c\u533a', root_identity: '123:456', request: original,
    provider_binding: { config_id: 'config_one', config_version: 1, provider_id: provider, api_profile: original.model.api_profile,
      endpoint: 'https://provider.example/v1', credential_ref: 'credential_one', purpose: 'generation', trusted_local_development: false },
    model_profile: { provider_id: provider, model_id: 'model_one', api_profile: original.model.api_profile,
      config_version: 1, adapter_version: 'langchain_models_v1', capability_version: 'capability_one' },
    thinking: false, streaming: true, capabilities: ['tool_calls'], permission_preset: 'ask',
    profile_id: 'profile_one', profile_version: 1, profile_sha256: 'b'.repeat(64),
    sources: [{ id: 'message_one', version: 2, content_hash: 'c'.repeat(64) }],
    tool_catalog: { catalog_id: 'catalog_one', version: 1, catalog_digest: 'd'.repeat(64),
      manifest_ref: { artifact_id: 'artifact_one', sha256: 'e'.repeat(64), size_bytes: 200, classification: 'restricted_raw' } },
    execution_mode: 'controlled_local', status: status() };
}
export function run() {
  return { id: 'run_one', session_id: 'session_one', workspace_id: 'workspace_one', status: 'queued', version: 1,
    execution_mode: 'controlled_local', pause_status: 'active', pause_generation: 0, received_input_seq: 1, applied_input_seq: 0,
    context_revision: 0, blocking_approval_id: null, blocking_question_id: null, last_event_seq: 1, validation_status: 'not_run',
    retry_of_run_id: null, created_at: '2026-12-07T00:00:00Z', finished_at: null, provider_id: 'openai', model_id: 'model_one', api_profile: 'openai.responses.v1' };
}
export function documents() {
  return { IntentReference: intent(), PrepareRequest: prepareRequest(), PreparedGeneration: prepared(),
    ConfirmRequest: { instance_id: 'desktop_instance', intent: intent(), confirmation_id: 'confirmation_one', secret: 'FAKE_secret!' },
    ResolveRequest: { instance_id: 'desktop_instance', intent: intent() },
    RevokeRequest: { instance_id: 'desktop_instance', intent: intent(), expected_run_version: null, idempotency_key: 'key_revoke' },
    GenerationStatus: status(), Error: { error_code: 'SERVICE_UNAVAILABLE' } };
}
