import type { MutationResult, ProfileHistory, ProfilePage, ProfileRecord, ProfilesDocuments, RecordResult } from './profileDocuments.js';

/** The registration mode describes new writes; each original record retains its own mode. */
interface LogicalProfileEnvelope {
  readonly contract_version: 'desktop-profiles.v2';
  readonly registration_mode: 'loop_only.v1';
}
export interface VersionedProfileRecord extends ProfileRecord {
  readonly limits_mode: 'budget.v1' | 'loop_only.v1';
}
export interface LogicalProfileMutationResult extends Omit<MutationResult, 'record'>, LogicalProfileEnvelope {
  readonly record: VersionedProfileRecord | null;
}
export interface LogicalProfileRecordResult extends Omit<RecordResult, 'record'>, LogicalProfileEnvelope {
  readonly record: VersionedProfileRecord | null;
}
export interface LogicalProfilePage extends Omit<ProfilePage, 'items'>, LogicalProfileEnvelope {
  readonly items: readonly VersionedProfileRecord[];
}
export interface LogicalProfileHistory extends Omit<ProfileHistory, 'items'>, LogicalProfileEnvelope {
  readonly items: readonly VersionedProfileRecord[];
}
export interface LogicalProfilesDocuments extends ProfilesDocuments {
  readonly ProfileRecord: VersionedProfileRecord;
  readonly MutationResult: LogicalProfileMutationResult;
  readonly RecordResult: LogicalProfileRecordResult;
  readonly ProfilePage: LogicalProfilePage;
  readonly ProfileHistory: LogicalProfileHistory;
}
