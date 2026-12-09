export interface UnittestScope {
  readonly executable: string;
  readonly selection: { readonly scope_id: string; readonly roots: readonly string[]; readonly required_files: readonly string[];
    readonly excluded_roots: readonly string[]; readonly version: 'validation-selection.v1' };
  readonly environment: { readonly distributions: readonly string[]; readonly environment_names: readonly string[];
    readonly configuration: readonly (readonly [string, string])[]; readonly version: 'validation-selection.v1' };
  readonly report_directory: string; readonly start_directory: string; readonly top_level_directory: string;
  readonly pattern: string; readonly timeout_seconds: number; readonly max_output_bytes: number;
  readonly limits: { readonly max_entries: number; readonly max_depth: number; readonly max_file_bytes: number;
    readonly max_total_bytes: number; readonly max_document_bytes: number; readonly max_cases: number; readonly max_distributions: number };
}
export interface WorkspaceValidationRecord {
  readonly workspace_id: string; readonly version: number; readonly sha256: string;
  readonly scopes: readonly UnittestScope[]; readonly created_at: string;
}
export interface WorkspaceValidationRequest {
  readonly workspaceId: string; readonly expectedVersion: number | null; readonly requestId: string;
  readonly scopes: readonly UnittestScope[];
}
export type WorkspaceValidationResult = { readonly ok: true; readonly workspaceId: string; readonly record: WorkspaceValidationRecord | null }
  | { readonly ok: false; readonly code: string; readonly uncertain?: boolean };
export interface WorkspaceValidationBridge {
  getWorkspaceValidation(workspaceId: string): Promise<WorkspaceValidationResult>;
  saveWorkspaceValidation(request: WorkspaceValidationRequest): Promise<WorkspaceValidationResult>;
}
