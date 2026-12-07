import { documents as logicalDocuments, envelope as logicalEnvelope, record as logicalRecord } from './logical-profile-fixtures.mjs';

export function record({ combined = true, ...options } = {}) {
  const value = logicalRecord(options);
  if (combined) {
    value.model_profile.capability_version = value.policy.policy_id = 'desktop-agent-logical-v1';
    value.capabilities = ['workspace_read', 'workspace_write', 'process_execute'];
  }
  return value;
}
export function envelope() { return { ...logicalEnvelope(), contract_version: 'desktop-profiles.v3' }; }
export function documents() {
  const values = logicalDocuments();
  values.ProfileRecord = record();
  for (const kind of ['MutationResult', 'RecordResult']) values[kind] = { ...values[kind], ...envelope(), record: record() };
  for (const kind of ['ProfilePage', 'ProfileHistory']) values[kind] = { ...values[kind], ...envelope(), items: [record()] };
  return values;
}
export function registration(options) {
  const value = record(options);
  return { ...envelope(), record: value, receipt: { action: 'register', idempotency_key: 'original_key',
    config_id: value.proposal.config_id, config_version: value.profile_version, profile_sha256: value.profile_sha256,
    completed_at: value.created_at } };
}
