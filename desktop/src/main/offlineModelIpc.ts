import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import type { OfflineModelResult } from '../shared/offlineModel.js';
import { OfflineModelSettings } from './offlineModelSettings.js';
import { OfflineModelError } from './offlineModel.js';

const channels = ['offline-model:state', 'offline-model:select', 'offline-model:verify', 'offline-model:cancel', 'offline-model:forget', 'offline-model:download', 'offline-model:set-enabled'] as const;
export interface OfflineModelPicker {
  open(kind: 'directory' | 'weight_file'): Promise<{ canceled: boolean; filePaths: string[] }>;
  dismiss(): void;
}
export class OfflineModelIpc {
  #document = {};
  #closed = false;
  #pending = 0;
  constructor(private readonly ipc: Pick<IpcMain, 'handle' | 'removeHandler'>,
    private readonly valid: (event: IpcMainInvokeEvent) => boolean,
    private readonly settings: OfflineModelSettings, private readonly picker: OfflineModelPicker) {
    for (const channel of channels) ipc.handle(channel, (event, ...args: unknown[]) => this.invoke(event, channel, args));
  }
  async invoke(event: IpcMainInvokeEvent, channel: typeof channels[number], args: unknown[]): Promise<OfflineModelResult> {
    const document = this.#document;
    const current = () => !this.#closed && document === this.#document && this.valid(event);
    if (!current()) return { ok: false, code: 'OFFLINE_MODEL_UNAVAILABLE' };
    if (this.#pending >= 8) return { ok: false, code: 'OFFLINE_MODEL_BUSY' };
    const argument = args[0];
    if (channel === 'offline-model:select' ? args.length !== 1 || !['directory', 'weight_file'].includes(argument as string)
      : channel === 'offline-model:cancel' ? args.length !== 1 || typeof argument !== 'string' || !/^[a-f0-9-]{36}$/.test(argument)
      : channel === 'offline-model:download' ? args.length !== 1 || typeof argument !== 'string' || !/^[a-f0-9]{64}$/.test(argument)
      : channel === 'offline-model:set-enabled' ? args.length !== 1 || typeof argument !== 'boolean'
      : args.length !== 0) return { ok: false, code: 'OFFLINE_MODEL_INVALID_REQUEST' };
    this.#pending += 1;
    try {
      await this.settings.initialize();
      if (!current()) return { ok: false, code: 'OFFLINE_MODEL_CANCELLED' };
      if (channel === 'offline-model:state') await this.settings.refreshBackend();
      if (channel === 'offline-model:select') await this.settings.select(() => this.picker.open(argument as 'directory' | 'weight_file'), current);
      if (channel === 'offline-model:verify') await this.settings.verify(current);
      if (channel === 'offline-model:forget') await this.settings.forget(current);
      if (channel === 'offline-model:download') await this.settings.download(argument as string, current);
      if (channel === 'offline-model:set-enabled') await this.settings.setEnabled(argument as boolean, current);
      if (channel === 'offline-model:cancel') {
        if (this.settings.state.operationId === argument) this.picker.dismiss();
        await this.settings.cancel(argument as string);
      }
      return current() ? { ok: true, state: this.settings.state } : { ok: false, code: 'OFFLINE_MODEL_CANCELLED' };
    } catch (error) {
      return { ok: false, code: error instanceof OfflineModelError ? error.code : 'OFFLINE_MODEL_STORAGE_FAILED' };
    } finally { this.#pending -= 1; }
  }
  resetRenderer(): void {
    this.#document = {};
    const id = this.settings.state.operationId;
    this.picker.dismiss();
    if (id) void this.settings.cancel(id).catch(() => undefined);
  }
  async close(): Promise<void> {
    this.#closed = true; this.resetRenderer();
    for (const channel of channels) this.ipc.removeHandler(channel);
    await this.settings.close();
  }
}
