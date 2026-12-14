import type { BrowserWindow, MessageBoxOptions, Screen } from 'electron';
import { GenerationError } from './generationCodec.js';

export interface NativeGenerationDocument {
  readonly window: BrowserWindow;
  readonly document: object;
}
export interface ApplicationGenerationDialogPresenter {
  present(owner: BrowserWindow, options: MessageBoxOptions): Promise<{ response: number }>;
}

/** Main supplies an opaque document identity and the original trusted window. */
export class NativeGenerationDialog {
  #active: AbortController | undefined;
  #closed = false;
  #revision = 0;

  constructor(private readonly current: () => NativeGenerationDocument | null,
    private readonly presenter: ApplicationGenerationDialogPresenter,
    private readonly displays: Pick<Screen, 'getDisplayMatching'>) {}

  readonly showMessageBox = async (options: MessageBoxOptions): Promise<{ response: number }> => {
    if (this.#closed) throw new GenerationError('GENERATION_DIALOG_UNAVAILABLE');
    if (this.#active) throw new GenerationError('GENERATION_CONFIRMATION_PENDING');
    const original = this.current();
    if (!original || original.window.isDestroyed() || original.window.webContents.isDestroyed()) {
      throw new GenerationError('GENERATION_DIALOG_UNAVAILABLE');
    }
    const { window: owner, document } = original;
    const display = this.displays.getDisplayMatching(owner.getBounds());
    const geometry = () => {
      const selected = this.displays.getDisplayMatching(owner.getBounds());
      return selected.id === display.id && selected.scaleFactor === display.scaleFactor
        && selected.workArea.width === display.workArea.width && selected.workArea.height === display.workArea.height;
    };
    if (display.workArea.width < 640 || display.workArea.height < 480) {
      throw new GenerationError('GENERATION_CONFIRMATION_TOO_LARGE');
    }
    const lines = (options.detail ?? '').split('\n');
    if (lines.length > 42 || lines.some((line) => [...line].reduce((width, character) =>
      width + (/^[\x20-\x7e]$/.test(character) && !/[MWmw@#%&]/.test(character) ? 1 : 2), 0) > 48)) {
      throw new GenerationError('GENERATION_CONFIRMATION_TOO_LARGE');
    }
    const groups: string[][] = [];
    for (const line of lines) {
      if (line.startsWith('  ') && groups.length) groups[groups.length - 1]!.push(line);
      else groups.push([line]);
    }
    const pages: string[] = [];
    let pageLines: string[] = [];
    for (const group of groups) {
      if (group.length > 12) throw new GenerationError('GENERATION_CONFIRMATION_TOO_LARGE');
      if (pageLines.length + group.length > 12) {
        pages.push(pageLines.join('\n'));
        pageLines = [];
      }
      pageLines.push(...group);
    }
    if (pageLines.length) pages.push(pageLines.join('\n'));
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
        && selected?.window === owner && selected.document === document && geometry();
    };
    try {
      if (!unchanged()) throw new GenerationError('GENERATION_SELECTION_CHANGED');
      let page = 0;
      while (page < pages.length) {
        const last = page === pages.length - 1;
        const pageOptions: MessageBoxOptions = pages.length === 1 ? options : {
          ...options, message: `Review Run (${page + 1}/${pages.length})`, detail: pages[page],
          buttons: ['Cancel', last ? 'Authorize Run' : 'Next', ...(page > 0 ? ['Back'] : [])],
          defaultId: 0, cancelId: 0,
        };
        let result;
        try { result = await this.presenter.present(owner, { ...pageOptions, signal }); }
        catch { throw new GenerationError('GENERATION_DIALOG_UNAVAILABLE'); }
        if (!unchanged()) throw new GenerationError('GENERATION_SELECTION_CHANGED');
        if (result.response === 2 && page > 0 && pages.length > 1) { page--; continue; }
        if (result.response !== 1) return { response: 0 };
        if (last) return { response: 1 };
        page++;
      }
      throw new GenerationError('GENERATION_DIALOG_UNAVAILABLE');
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
