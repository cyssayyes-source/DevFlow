import type { RunSelection, RunStoreState } from './runProjection.js';

export type { RunSelection, RunStoreState };

export type ObservationResult = { readonly ok: true }
  | { readonly ok: false; readonly code: 'BACKEND_UNAVAILABLE' | 'INVALID_OBSERVATION'
    | 'OBSERVATION_LIMIT' | 'RUN_SELECTION_CONFLICT' };

export type ObservationRetryResult = ObservationResult
  | { readonly ok: false; readonly code: 'OBSERVATION_RETRY_UNAVAILABLE' };

const retryableErrors = new Set(['BACKEND_TIMEOUT', 'BACKEND_BUSY', 'BACKEND_NETWORK_ERROR', 'BACKEND_STREAM_ENDED',
  'BACKEND_HTTP_408', 'BACKEND_HTTP_429', 'BACKEND_HTTP_500', 'BACKEND_HTTP_502', 'BACKEND_HTTP_503', 'BACKEND_HTTP_504']);

/** A user retry retains the store and its protocol/version fences. */
export function canRetryRunObservation(state: RunStoreState | null | undefined): boolean {
  return state?.connection === 'blocked' && state.stale && retryableErrors.has(state.error ?? '');
}

export type RunObservationUpdate = {
  readonly subscriptionId: string;
  readonly delivery: number;
} & ({ readonly kind: 'state'; readonly state: RunStoreState }
  | { readonly kind: 'error'; readonly code: 'OBSERVATION_TIMEOUT' });

export type RunObservation = { readonly kind: 'state'; readonly state: RunStoreState }
  | { readonly kind: 'error'; readonly code: string };

export interface RunObservationBridge {
  observeRun(selection: RunSelection, listener: (update: RunObservation) => void): () => void;
  retryRunObservation(selection: RunSelection): Promise<ObservationRetryResult>;
}
