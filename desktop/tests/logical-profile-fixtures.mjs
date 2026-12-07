import { documents as legacyDocuments, envelope as legacyEnvelope, record as legacyRecord } from './profile-fixtures.mjs';

export function record({ logical = true, ...options } = {}) {
  const value = { ...legacyRecord(options), limits_mode: logical ? 'loop_only.v1' : 'budget.v1' };
  if (logical) {
    value.model_profile.adapter_version = 'langchain_attempt_v1';
    value.model_profile.capability_version = value.policy.policy_id = 'desktop-readonly-logical-v1';
  }
  return value;
}
export function envelope() {
  return { ...legacyEnvelope(), contract_version: 'desktop-profiles.v2', registration_mode: 'loop_only.v1' };
}
export function documents() {
  const values = legacyDocuments();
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
