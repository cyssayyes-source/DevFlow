export interface ProjectionReadRequest {
  readonly run_id: string;
  readonly artifact_id: string;
  readonly sha256: string;
  readonly offset: number;
  readonly limit: number;
}
export interface ProjectionPage {
  readonly protocol_version: 1;
  readonly run_id: string;
  readonly artifact_id: string;
  readonly sha256: string;
  readonly classification: 'redacted_projection';
  readonly size_bytes: number;
  readonly offset: number;
  readonly next_offset: number | null;
  readonly total_code_points: number;
  readonly text: string;
  readonly truncated: boolean;
  readonly projection_rule_version: number;
}
export interface ProjectionReference {
  readonly artifact_id: string;
  readonly sha256: string;
  readonly size_bytes: number;
  readonly classification: 'redacted_projection';
}
export type ProjectionContentReference = Omit<ProjectionReference, 'size_bytes'> & {
  readonly size_bytes?: number;
  readonly total_code_points?: number;
  readonly projection_rule_version?: number;
};
export type ProjectionReadResult = { readonly ok: true; readonly page: ProjectionPage }
  | { readonly ok: false; readonly code: 'PROJECTION_INVALID_REQUEST' | 'PROJECTION_UNAVAILABLE'
    | 'PROJECTION_BUSY' | 'PROJECTION_INTERRUPTED' | 'PROJECTION_READ_FAILED' };
export interface ProjectionContentBridge {
  readProjection(request: ProjectionReadRequest): Promise<ProjectionReadResult>;
}
