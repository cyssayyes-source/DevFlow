export type SkillSourceRecord = Readonly<{
  source_id: string; scope: 'user' | 'workspace'; workspace_id: string | null;
  root_name: string; enabled: boolean; config_version: number;
}>;
export type SkillSourceRequest =
  | Readonly<{ operation: 'list'; workspaceId: string | null; includeDisabled?: boolean }>
  | Readonly<{ operation: 'register'; selectionId: string; sourceId: string; scope: 'user' | 'workspace';
      workspaceId: string | null; expectedVersion: number | null }>
  | Readonly<{ operation: 'setEnabled'; sourceId: string; enabled: boolean; expectedVersion: number }>;
export type SkillSourceReply =
  | Readonly<{ ok: true; sources: readonly SkillSourceRecord[] }>
  | Readonly<{ ok: true; source: SkillSourceRecord }>
  | Readonly<{ ok: false; code: string }>;
export interface SkillSourceDirectorySelection {
  readonly selectionId: string;
  readonly name: string;
}
export interface SkillSourceBridge {
  selectSkillSourceDirectory(): Promise<SkillSourceDirectorySelection | null>;
  manageSkillSources(request: SkillSourceRequest): Promise<SkillSourceReply>;
}

