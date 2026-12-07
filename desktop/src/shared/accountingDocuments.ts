export interface RunAccounting {
  readonly contract_version: 'run-accounting.v1';
  readonly run_id: string;
  readonly limits_ref: string;
  readonly limits: { readonly mode: 'loop_only.v1'; readonly max_loops: number };
  readonly consumed: {
    readonly logical_steps: number; readonly model_attempts: number; readonly tokens: number;
    readonly graph_steps: number; readonly active_seconds: number;
  };
  readonly reserved: { readonly tokens: number; readonly active_seconds: number };
  readonly measurement_quality: 'measured' | 'estimated' | 'unknown';
}

export interface AccountingEvent {
  readonly schema_version: 3;
  readonly type: 'accounting.updated';
  readonly run_id: string;
  readonly seq: number;
  readonly run_version: number;
  readonly occurred_at: string;
  readonly payload: RunAccounting;
}

export interface AccountingDocuments {
  readonly RunAccounting: RunAccounting;
  readonly AccountingEvent: AccountingEvent;
}
export type AccountingKind = keyof AccountingDocuments;
