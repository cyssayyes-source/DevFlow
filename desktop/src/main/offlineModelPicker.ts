import { BrowserWindow, dialog } from 'electron';
import type { OfflineModelPicker } from './offlineModelIpc.js';

/** Keep the visible modal and its original owner alive until the user dismisses it. */
export class NativeOfflineModelPicker implements OfflineModelPicker {
  #active = false;
  #cancelled = false;
  constructor(private readonly parent: () => BrowserWindow | null) {}
  async open(kind: 'directory' | 'weight_file'): Promise<{ canceled: boolean; filePaths: string[] }> {
    const parent = this.parent();
    if (!parent || parent.isDestroyed() || this.#active) return { canceled: true, filePaths: [] };
    this.#active = true;
    this.#cancelled = false;
    try {
      const result = await dialog.showOpenDialog(parent, kind === 'directory'
        ? { properties: ['openDirectory'] }
        : { properties: ['openFile'], filters: [{ name: 'ONNX', extensions: ['onnx'] }] });
      return this.#cancelled || parent.isDestroyed() ? { canceled: true, filePaths: [] } : result;
    } finally {
      this.#active = false;
    }
  }
  dismiss(): void {
    // Electron's open dialog has no abort API. Destroying its window can strand its Promise on Windows.
    // Mark the result unusable and retain the visible dialog; cancel/exit joins its real completion.
    this.#cancelled = true;
  }
}
