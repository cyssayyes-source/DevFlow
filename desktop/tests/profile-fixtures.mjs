// Pure non-secret fixture factories shared by the profile codec and main client tests.
export function proposal({ config_id = 'config_one', version = 1, provider = 'openai' } = {}) {
  return { config_id, expected_version: version === 1 ? null : version - 1, provider_id: provider,
    endpoint: 'https://provider.example/v1', credential_ref: 'credential_one', model_id: 'model_one', thinking: provider === 'deepseek', streaming: true };
}
export function record({ config_id = 'config_one', version = 1, provider = 'openai', status = 'current' } = {}) {
  const selected = proposal({ config_id, version, provider });
  const api_profile = provider === 'openai' ? 'openai.responses.v1' : 'deepseek.chat-completions.v1';
  return { proposal: selected,
    provider_binding: { config_id, config_version: version, provider_id: provider, api_profile, endpoint: selected.endpoint,
      credential_ref: selected.credential_ref, purpose: 'generation', trusted_local_development: false },
    model_profile: { provider_id: provider, model_id: selected.model_id, api_profile, config_version: version,
      adapter_version: 'langchain_models_v1', capability_version: 'desktop-readonly-v1' },
    profile_id: 'desktop_profile', profile_version: version, profile_sha256: 'a'.repeat(64),
    policy: { policy_id: 'desktop-readonly-v1', version: 1, max_output_tokens: 4096, timeout_seconds: 60, max_tool_calls: 4 },
    tool_catalog: { catalog_id: 'catalog_one', version: 1, catalog_digest: 'b'.repeat(64),
      manifest_ref: { artifact_id: 'artifact_one', sha256: 'c'.repeat(64), size_bytes: 100, classification: 'restricted_raw' } },
    capabilities: ['workspace_read'], created_at: '2026-12-07T00:00:00Z', status,
    revoked_at: status === 'revoked' ? '2026-12-07T00:01:00Z' : null };
}
export function receipt({ action = 'register', config_id = 'config_one', version = 1 } = {}) {
  return { action, idempotency_key: 'original_key', config_id, config_version: version,
    profile_sha256: 'a'.repeat(64), completed_at: '2026-12-07T00:01:00Z' };
}
export function envelope() { return { instance_id: 'desktop_instance', selection_mode: 'current_on_prepare' }; }
export function documents() {
  const instance = { instance_id: 'desktop_instance' };
  return { Proposal: proposal(), RegisterRequest: { ...instance, idempotency_key: 'original_key', proposal: proposal() },
    RevokeRequest: { ...instance, idempotency_key: 'revoke_key', config_id: 'config_one', expected_version: 1 },
    GetRequest: { ...instance, config_id: 'config_one', version: null }, ListRequest: { ...instance, after: '', limit: 50 },
    HistoryRequest: { ...instance, config_id: 'config_one', after_version: 0, limit: 50 },
    ProfileRecord: record(), MutationReceipt: receipt(), MutationResult: { ...envelope(), receipt: receipt(), record: record() },
    RecordResult: { ...envelope(), record: record() }, ProfilePage: { ...envelope(), items: [record()], next_after: 'config_one' },
    ProfileHistory: { ...envelope(), config_id: 'config_one', items: [record()], next_after_version: 1 },
    Error: { error_code: 'DESKTOP_PROFILE_UNAVAILABLE' } };
}
