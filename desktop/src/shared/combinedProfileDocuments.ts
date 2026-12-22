import type { MutationResult, ProfileHistory, ProfilePage, ProfilesDocuments, RecordResult } from './profileDocuments.js';
import type { VersionedProfileRecord } from './logicalProfileDocuments.js';

/** Registration capability does not upgrade an original record or authorize its tools. */
export interface CompactionProfileRecord extends VersionedProfileRecord {
  readonly limits_mode: 'loop_only.v1';
  readonly compaction_policy: { readonly policy_id: 'formal-history-auto.v1'; readonly trigger_percent: number; readonly retain_recent_groups: number };
  readonly compaction_instruction: { readonly version: string; readonly sha256: string };
}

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

type CompactionRecord = VersionedProfileRecord | CompactionProfileRecord;
type CompactionResult<T> = Omit<T, 'contract_version' | 'record' | 'items'> & {
  readonly contract_version: 'desktop-profiles.v4';
} & (T extends { readonly items: unknown } ? { readonly items: readonly CompactionRecord[] }
  : { readonly record: CompactionRecord | null });

export interface CompactionProfilesDocuments extends ProfilesDocuments {
  readonly ProfileRecord: CompactionRecord;
  readonly MutationResult: CompactionResult<CombinedProfileMutationResult>;
  readonly RecordResult: CompactionResult<CombinedProfileRecordResult>;
  readonly ProfilePage: CompactionResult<CombinedProfilePage>;
  readonly ProfileHistory: CompactionResult<CombinedProfileHistory>;
}
