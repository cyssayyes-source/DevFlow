export interface BackendLifecycleState {
  readonly phase: 'unavailable' | 'starting' | 'ready' | 'reconciling' | 'stopping' | 'stopped' | 'failed';
  readonly health: 'healthy' | 'storage_fault' | 'reconciling' | null;
  readonly capabilities: readonly string[];
  readonly code: string | null;
  readonly shutdown: { readonly activeRuns: number; readonly pendingDrain: readonly string[] } | null;
}

export interface BackendLifecycleBridge {
  getBackendStatus(): Promise<BackendLifecycleState>;
}
