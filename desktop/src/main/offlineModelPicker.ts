import type { BrowserWindow } from 'electron';
import { AppDialogBroker } from './appDialog.js';
import type { OfflineModelPicker } from './offlineModelIpc.js';

/** Keep the in-app picker request bound to its original window until dismissal. */
export class ApplicationOfflineModelPicker implements OfflineModelPicker {
  #active = false;
  #cancelled = false;
  #controller: AbortController | undefined;
  constructor(private readonly parent: () => BrowserWindow | null, private readonly dialogs: AppDialogBroker,
    private readonly chinese: () => boolean = () => true) {}
  async open(kind: 'directory' | 'weight_file'): Promise<{ canceled: boolean; filePaths: string[] }> {
    const parent = this.parent();
    if (!parent || parent.isDestroyed() || this.#active) return { canceled: true, filePaths: [] };
    this.#active = true;
    this.#cancelled = false;
    const controller = this.#controller = new AbortController();
    try {
      const zh = this.chinese();
      const result = await this.dialogs.request(parent, { kind: 'picker', title: kind === 'directory'
          ? (zh ? '选择模型目录' : 'Choose model folder') : (zh ? '选择 ONNX 权重文件' : 'Choose ONNX weights file'),
        message: kind === 'directory' ? (zh ? '选择包含模型文件的文件夹。' : 'Choose the folder containing model files.')
          : (zh ? '选择 .onnx 权重文件。' : 'Choose an .onnx weights file.'), pickerKind: kind === 'directory' ? 'directory' : 'file',
        initialPath: process.env.USERPROFILE ?? process.env.HOME ?? 'C:\\', extensions: kind === 'weight_file' ? ['onnx'] : undefined }, controller.signal);
      return this.#cancelled || parent.isDestroyed() || result.canceled || result.response !== 1
        ? { canceled: true, filePaths: [] } : { canceled: false, filePaths: [...(result.filePaths ?? [])] };
    } finally {
      if (this.#controller === controller) this.#controller = undefined;
      this.#active = false;
    }
  }
  dismiss(): void {
    // Electron's open dialog has no abort API. Destroying its window can strand its Promise on Windows.
    // Mark the result unusable and retain the visible dialog; cancel/exit joins its real completion.
    this.#cancelled = true;
    this.#controller?.abort();
  }
}
