import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import type { ProjectionPage, ProjectionReadRequest, ProjectionReadResult } from '../../shared/projectionContent.js';
import { DesktopLifecycleCodec } from './lifecycleCodec.js';

interface ProjectionReader { readProjection(request: ProjectionReadRequest, signal: AbortSignal): Promise<ProjectionPage> }
const channel = 'backend:read-projection';

/** A bounded display capability. The backend rechecks Run ownership and artifact classification. */
export class ProjectionContentIpc {
  readonly #ipc: Pick<IpcMain, 'handle' | 'removeHandler'>;
  readonly #validSender: (event: IpcMainInvokeEvent) => boolean;
  readonly #codec = new DesktopLifecycleCodec();
  #reader: ProjectionReader | undefined;
  #renderer = new AbortController();
  #pending = 0;
  #closed = false;
  constructor(ipc: Pick<IpcMain, 'handle' | 'removeHandler'>, validSender: (event: IpcMainInvokeEvent) => boolean) {
    this.#ipc = ipc;
    this.#validSender = validSender;
    ipc.handle(channel, (event, ...args: unknown[]) => this.read(event, args));
  }
  bind(reader: ProjectionReader): void {
    if (this.#closed || this.#reader) throw new Error('PROJECTION_BINDING_EXISTS');
    this.#reader = reader;
  }
  resetRenderer(): void {
    this.#renderer.abort();
    if (!this.#closed) this.#renderer = new AbortController();
  }
  close(): void {
    this.#closed = true;
    this.resetRenderer();
    this.#reader = undefined;
    this.#ipc.removeHandler(channel);
  }
  private async read(event: IpcMainInvokeEvent, args: readonly unknown[]): Promise<ProjectionReadResult> {
    if (!this.#validSender(event) || args.length !== 1) return { ok: false, code: 'PROJECTION_INVALID_REQUEST' };
    let request: ProjectionReadRequest;
    try {
      this.#codec.validate('ProjectionReadRequest', args[0]);
      request = structuredClone(args[0]) as ProjectionReadRequest;
    } catch { return { ok: false, code: 'PROJECTION_INVALID_REQUEST' }; }
    if (!this.#reader || this.#closed) return { ok: false, code: 'PROJECTION_UNAVAILABLE' };
    // Leave lifecycle transport capacity for readiness and managed shutdown.
    if (this.#pending >= 2) return { ok: false, code: 'PROJECTION_BUSY' };
    const renderer = this.#renderer;
    const signal = AbortSignal.any([renderer.signal, AbortSignal.timeout(15_000)]);
    this.#pending += 1;
    try {
      const page = await this.#reader.readProjection(request, signal);
      if (signal.aborted || this.#closed || renderer !== this.#renderer || !this.#validSender(event)) {
        return { ok: false, code: 'PROJECTION_INTERRUPTED' };
      }
      this.#codec.validate('ProjectionPage', page);
      if (page.run_id !== request.run_id || page.artifact_id !== request.artifact_id || page.sha256 !== request.sha256
        || page.offset !== request.offset || [...page.text].length > request.limit) throw new Error('Mismatched projection');
      return { ok: true, page };
    } catch {
      return { ok: false, code: signal.aborted ? 'PROJECTION_INTERRUPTED' : 'PROJECTION_READ_FAILED' };
    } finally { this.#pending -= 1; }
  }
}
