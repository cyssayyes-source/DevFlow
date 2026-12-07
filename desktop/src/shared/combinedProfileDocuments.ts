import type { MutationResult, ProfileHistory, ProfilePage, ProfilesDocuments, RecordResult } from './profileDocuments.js';
import type { VersionedProfileRecord } from './logicalProfileDocuments.js';

/** Registration capability does not upgrade an original record or authorize its tools. */
interface CombinedProfileEnvelope {
  readonly contract_version: 'desktop-profiles.v3';
  readonly registration_mode: 'loop_only.v1';
}
export interface CombinedProfileMutationResult extends Omit<MutationResult, 'record'>, CombinedProfileEnvelope {
  readonly record: VersionedProfileRecord | null;
}
export interface CombinedProfileRecordResult extends Omit<RecordResult, 'record'>, CombinedProfileEnvelope {
  readonly record: VersionedProfileRecord | null;
}
export interface CombinedProfilePage extends Omit<ProfilePage, 'items'>, CombinedProfileEnvelope {
  readonly items: readonly VersionedProfileRecord[];
}
export interface CombinedProfileHistory extends Omit<ProfileHistory, 'items'>, CombinedProfileEnvelope {
  readonly items: readonly VersionedProfileRecord[];
}
export interface CombinedProfilesDocuments extends ProfilesDocuments {
  readonly ProfileRecord: VersionedProfileRecord;
  readonly MutationResult: CombinedProfileMutationResult;
  readonly RecordResult: CombinedProfileRecordResult;
  readonly ProfilePage: CombinedProfilePage;
  readonly ProfileHistory: CombinedProfileHistory;
}
