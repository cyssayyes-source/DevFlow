import type { RunPage, RunPageBridge, RunPageRequest } from '../../../shared/runPages.js';

interface PageState { readonly loading: boolean; readonly value: RunPage | null; readonly error: string | null }
export const emptyPageState: PageState = Object.freeze({ loading: false, value: null, error: null });
/** One page per mounted collection; snapshot replacement retires all earlier reads. */
export class RunPageModel {
  readonly #bridge: RunPageBridge;
  readonly #binding: Omit<RunPageRequest, 'direction' | 'page'>;
  readonly #listeners = new Set<() => void>();
  #state: PageState = emptyPageState;
  #generation = 0;
  #initialized = false;
  constructor(bridge: RunPageBridge, binding: Omit<RunPageRequest, 'direction' | 'page'>) {
    this.#bridge = bridge;
    this.#binding = Object.freeze({ ...binding });
  }
  snapshot = (): PageState => this.#state;
  subscribe = (listener: () => void): (() => void) => { this.#listeners.add(listener); return () => { this.#listeners.delete(listener); }; };
  cancel(): void { this.#generation += 1; this.#initialized = false; this.update(emptyPageState); }
  async load(direction: 'first' | 'next'): Promise<void> {
    if (this.#state.loading) return;
    const generation = ++this.#generation;
    const currentValidation = this.#binding.collection === 'currentValidation';
    this.update({ ...this.#state, loading: true, error: null });
    try {
      // A remounted panel explicitly resets the main-owned cursor before its first next-page action.
      for (const action of direction === 'next' && !this.#initialized ? ['first', 'next'] as const : [direction]) {
        const page = action === 'first' ? 0 : this.#state.value?.page ?? 0;
        const result = await this.#bridge.readRunPage({ ...this.#binding, direction: action, page });
        if (generation !== this.#generation) return;
        if (!result.ok) {
          if (currentValidation) this.#initialized = false;
          this.update({ ...this.#state, ...(currentValidation ? { value: null } : {}), loading: false, error: result.code }); return;
        }
        const value = result.value;
        if (value.runId !== this.#binding.runId || value.version !== this.#binding.version || value.sequence !== this.#binding.sequence
          || value.collection !== this.#binding.collection || value.page !== (action === 'first' ? 0 : page + 1)) throw new Error('Invalid page binding');
        this.#initialized = true;
        this.update({ value, loading: true, error: null });
      }
      this.update({ ...this.#state, loading: false });
    } catch {
      if (generation === this.#generation) {
        if (currentValidation) this.#initialized = false;
        this.update({ ...this.#state, ...(currentValidation ? { value: null } : {}), loading: false, error: 'RUN_PAGE_FAILED' });
      }
    }
  }
  private update(state: PageState): void { this.#state = Object.freeze(state); for (const listener of this.#listeners) listener(); }
}
