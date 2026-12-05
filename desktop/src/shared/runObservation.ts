import type { RunSelection, RunStoreState } from './runProjection.js';

export type { RunSelection, RunStoreState };

export type ObservationResult = { readonly ok: true }
  | { readonly ok: false; readonly code: 'BACKEND_UNAVAILABLE' | 'INVALID_OBSERVATION'
    | 'OBSERVATION_LIMIT' | 'RUN_SELECTION_CONFLICT' };

export type RunObservationUpdate = {
  readonly subscriptionId: string;
  readonly delivery: number;
} & ({ readonly kind: 'state'; readonly state: RunStoreState }
  | { readonly kind: 'error'; readonly code: 'OBSERVATION_TIMEOUT' });

export type RunObservation = { readonly kind: 'state'; readonly state: RunStoreState }
  | { readonly kind: 'error'; readonly code: string };

export interface RunObservationBridge {
  observeRun(selection: RunSelection, listener: (update: RunObservation) => void): () => void;
}
