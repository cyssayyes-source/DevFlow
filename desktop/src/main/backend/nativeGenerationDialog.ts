import type { BrowserWindow, Dialog, MessageBoxOptions } from 'electron';
import { GenerationError } from './generationCodec.js';

export interface NativeGenerationDocument {
  readonly window: BrowserWindow;
  readonly document: object;
}

/** Main supplies an opaque document identity and the original trusted window. */
export class NativeGenerationDialog {
  #active: AbortController | undefined;
  #closed = false;
  #revision = 0;

  constructor(private readonly current: () => NativeGenerationDocument | null,
    private readonly native: Pick<Dialog, 'showMessageBox'>) {}

  readonly showMessageBox = async (options: MessageBoxOptions): Promise<{ response: number }> => {
    if (this.#closed) throw new GenerationError('GENERATION_DIALOG_UNAVAILABLE');
    if (this.#active) throw new GenerationError('GENERATION_CONFIRMATION_PENDING');
    const original = this.current();
    if (!original || original.window.isDestroyed() || original.window.webContents.isDestroyed()) {
      throw new GenerationError('GENERATION_DIALOG_UNAVAILABLE');
    }
    const { window: owner, document } = original;
    const contents = owner.webContents;
    const controller = new AbortController();
    const revision = this.#revision;
    this.#active = controller;
    const cancel = () => controller.abort();
    const navigate = (_event: unknown, _url: string, _inPlace: boolean, isMainFrame: boolean) => {
      if (isMainFrame) cancel();
    };
    owner.on('closed', cancel);
    contents.on('destroyed', cancel);
    contents.on('render-process-gone', cancel);
    contents.on('did-start-navigation', navigate);
    const signal = options.signal ? AbortSignal.any([options.signal, controller.signal]) : controller.signal;
    const unchanged = () => {
      const selected = this.current();
      return !this.#closed && revision === this.#revision && !signal.aborted
        && !owner.isDestroyed() && !contents.isDestroyed()
        && selected?.window === owner && selected.document === document;
    };
    try {
      if (!unchanged()) throw new GenerationError('GENERATION_SELECTION_CHANGED');
      let result;
      try { result = await this.native.showMessageBox(owner, { ...options, signal }); }
      catch { throw new GenerationError('GENERATION_DIALOG_UNAVAILABLE'); }
      if (!unchanged()) throw new GenerationError('GENERATION_SELECTION_CHANGED');
      return { response: result.response === 1 ? 1 : 0 };
    } finally {
      owner.removeListener('closed', cancel);
      contents.removeListener('destroyed', cancel);
      contents.removeListener('render-process-gone', cancel);
      contents.removeListener('did-start-navigation', navigate);
      if (this.#active === controller) this.#active = undefined;
    }
  };

  invalidate(): void { this.#revision += 1; this.#active?.abort(); }
  close(): void { this.#closed = true; this.invalidate(); }
}
