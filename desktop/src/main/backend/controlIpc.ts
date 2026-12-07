import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import { RunControlBroker, type RunControlOperation, type RunControlSource } from './controlBroker.js';
import { BackendTransportError, type BackendHttpTransport } from './httpTransport.js';
import type { RunCommandResult } from '../../shared/runControl.js';

const channels = {
  'backend:pause-run': 'pauseRun',
  'backend:continue-run': 'continueRun',
  'backend:submit-guidance': 'submitGuidance',
  'backend:answer-question': 'answerQuestion',
  'backend:cancel-run': 'cancelRun',
  'backend:decide-approval': 'decideApproval',
  'backend:recover-run': 'recoverRun',
  'backend:retry-run': 'retryRun',
} as const satisfies Record<string, RunControlOperation>;

/** Fixed IPC capabilities. Binding and renderer lifetime remain main-process operations. */
export class RunControlIpc {
  readonly #ipc: Pick<IpcMain, 'handle' | 'removeHandler'>;
  readonly #validSender: (event: IpcMainInvokeEvent) => boolean;
  #broker: RunControlBroker | undefined;
  #renderer = new AbortController();
  #pending = 0;
  #closed = false;

  constructor(ipc: Pick<IpcMain, 'handle' | 'removeHandler'>, validSender: (event: IpcMainInvokeEvent) => boolean) {
    this.#ipc = ipc;
    this.#validSender = validSender;
    for (const [channel, operation] of Object.entries(channels)) {
      ipc.handle(channel, (event, ...args: unknown[]) => this.dispatch(event, operation, args));
    }
  }

  /** Called once by the verified backend owner; never exposed through IPC. */
  bind(transport: Pick<BackendHttpTransport, 'request'>, source: RunControlSource): void {
    if (this.#closed || this.#broker) throw new Error('CONTROL_BINDING_EXISTS');
    const signals = new WeakMap<AbortSignal, AbortSignal>();
    const rendererSignal = (command: AbortSignal): AbortSignal => {
      let combined = signals.get(command);
      if (!combined) {
        combined = AbortSignal.any([command, this.#renderer.signal]);
        signals.set(command, combined);
      }
      return combined;
    };
    this.#broker = new RunControlBroker({ request: (request, options = {}) => {
      const signal = options.signal ? rendererSignal(options.signal) : this.#renderer.signal;
      if (signal.aborted) return Promise.reject(new BackendTransportError('BACKEND_CANCELLED'));
      return transport.request(request, { ...options, signal });
    } }, {
      state: () => source.state(),
      available: () => source.available?.() !== false,
      recoveryAvailable: () => source.recoveryAvailable?.() === true,
      refresh: () => source.refresh(),
      referenceApprovalVerified: (approval) => source.referenceApprovalVerified?.(approval) === true,
      readiness: async (command) => {
        const signal = rendererSignal(command);
        if (signal.aborted) throw new BackendTransportError('BACKEND_CANCELLED');
        const readiness = await source.readiness(signal);
        if (signal.aborted) throw new BackendTransportError('BACKEND_CANCELLED');
        return readiness;
      },
    });
  }

  /** Abort transport from the old document while retaining immutable command history. */
  resetRenderer(): void {
    this.#renderer.abort();
    if (!this.#closed) this.#renderer = new AbortController();
  }

  async close(): Promise<void> {
    if (this.#closed) return;
    this.#closed = true;
    this.resetRenderer();
    for (const channel of Object.keys(channels)) this.#ipc.removeHandler(channel);
    await this.#broker?.close();
  }

  private async dispatch(event: IpcMainInvokeEvent, operation: RunControlOperation, args: readonly unknown[]): Promise<RunCommandResult> {
    if (!this.#validSender(event) || args.length !== 1) return { outcome: 'not_sent', code: 'INVALID_COMMAND' };
    if (this.#closed || !this.#broker) return { outcome: 'not_sent', code: 'BACKEND_UNAVAILABLE' };
    if (this.#pending >= 16) return { outcome: 'not_sent', code: 'COMMAND_BUSY' };
    const renderer = this.#renderer;
    this.#pending += 1;
    try {
      const result = await this.#broker.execute(operation, args[0]);
      if (this.#closed || renderer !== this.#renderer || !this.#validSender(event)) {
        if (result.outcome === 'accepted') this.#broker.receiptDelivery(args[0], false);
        return result.outcome === 'not_sent' && !('retained' in result) ? result : { outcome: 'unknown', code: 'COMMAND_DELIVERY_INTERRUPTED' };
      }
      if (result.outcome === 'accepted') this.#broker.receiptDelivery(args[0], true);
      return result;
    } catch { return { outcome: 'unknown', code: 'COMMAND_OUTCOME_UNKNOWN' }; }
    finally { this.#pending -= 1; }
  }
}
