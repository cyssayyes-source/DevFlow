export interface OfflineModelProgress {
  readonly checkedBytes: number; readonly totalBytes: number;
  readonly completedFiles: number; readonly totalFiles: number; readonly file: string | null;
}
export interface OfflineModelView {
  readonly revision: number;
  readonly phase: 'idle' | 'loading' | 'selecting' | 'downloading' | 'checking' | 'installing' | 'saving' | 'closed';
  readonly operationId: string | null;
  readonly model: { readonly name: string; readonly revision: string; readonly manifestSha256: string; readonly downloadSizeBytes: number; readonly files: number };
  readonly selection: { readonly id: string; readonly directory: string; readonly verifiedAt: string;
    readonly verification: 'unverified' | 'verified' | 'failed' } | null;
  readonly progress: OfflineModelProgress | null;
  readonly errorCode: string | null;
  readonly runtimeAvailable: boolean;
  readonly backend: {
    readonly connected: boolean; readonly enabled: boolean; readonly modelReady: boolean;
    readonly modelSelected: boolean; readonly settingsRevision: number | null; readonly errorCode: string | null;
  };
}
export type OfflineModelResult = { readonly ok: true; readonly state: OfflineModelView }
  | { readonly ok: false; readonly code: string };
export interface OfflineModelBridge {
  getOfflineModelState(): Promise<OfflineModelResult>;
  selectOfflineModel(kind: 'directory' | 'weight_file'): Promise<OfflineModelResult>;
  verifyOfflineModelSelection(): Promise<OfflineModelResult>;
  cancelOfflineModelOperation(operationId: string): Promise<OfflineModelResult>;
  forgetOfflineModelSelection(): Promise<OfflineModelResult>;
  downloadOfflineModel(manifestSha256: string): Promise<OfflineModelResult>;
  setOfflineModelEnabled(enabled: boolean): Promise<OfflineModelResult>;
}
