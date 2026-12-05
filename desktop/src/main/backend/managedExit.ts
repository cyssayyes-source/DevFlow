import type { BackendLifecycleState } from '../../shared/backendLifecycle.js';

interface ManagedBackend {
  readonly state: BackendLifecycleState;
  cancelAndExit(): Promise<boolean>;
}
export interface ManagedExitDialogs {
  confirm(state: BackendLifecycleState): Promise<boolean>;
  retry(state: BackendLifecycleState): Promise<boolean>;
  acknowledgeCrash(state: BackendLifecycleState): Promise<boolean>;
  progress(waiting: boolean): void;
}

/** One explicit native intent, bounded backend attempts, and no renderer exit authority. */
export class ManagedExit {
  readonly #backend: ManagedBackend;
  readonly #dialogs: ManagedExitDialogs;
  #pending: Promise<boolean> | undefined;
  #completed = false;
  constructor(backend: ManagedBackend, dialogs: ManagedExitDialogs) { this.#backend = backend; this.#dialogs = dialogs; }
  request(): Promise<boolean> {
    if (this.#completed) return Promise.resolve(true);
    this.#pending ??= this.run().finally(() => { this.#pending = undefined; });
    return this.#pending;
  }
  private async run(): Promise<boolean> {
    try {
      if (this.#backend.state.backendExit && this.#backend.state.phase !== 'stopped') return await this.crash();
      if (this.#backend.state.code !== 'BACKEND_NOT_INSTALLED' && !await this.#dialogs.confirm(this.#backend.state)) return false;
      this.#dialogs.progress(true);
      for (;;) {
        if (await this.#backend.cancelAndExit()) { this.#completed = true; return true; }
        if (this.#backend.state.backendExit) return await this.crash();
        if (!await this.#dialogs.retry(this.#backend.state)) return false;
      }
    } catch { return false; }
    finally { this.#dialogs.progress(false); }
  }
  private async crash(): Promise<boolean> {
    this.#completed = await this.#dialogs.acknowledgeCrash(this.#backend.state);
    return this.#completed;
  }
}
