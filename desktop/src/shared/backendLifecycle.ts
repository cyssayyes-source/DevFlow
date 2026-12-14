export interface BackendLifecycleState {
  readonly phase: 'unavailable' | 'starting' | 'ready' | 'reconciling' | 'stopping' | 'stopped' | 'failed';
  readonly health: 'healthy' | 'storage_fault' | 'reconciling' | null;
  readonly capabilities: readonly string[];
  readonly code: string | null;
  readonly backendExit: { readonly observation: 'original_process_exited'; readonly instanceId: string | null;
    readonly code: number | null; readonly signal: string | null; readonly runtimeSafety: 'unverified' } | null;
  readonly shutdown: { readonly activeRuns: number; readonly pendingDrain: readonly string[] } | null;
  /** Wall-clock duration from startup request to first ready readiness, for diagnostics only. */
  readonly startupElapsedMs: number | null;
}

export interface BackendLifecycleBridge {
  getBackendStatus(): Promise<BackendLifecycleState>;
}
