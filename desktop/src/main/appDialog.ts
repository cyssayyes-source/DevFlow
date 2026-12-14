import { randomUUID } from 'node:crypto';
import { readdir, realpath, stat } from 'node:fs/promises';
import { dirname, isAbsolute, join } from 'node:path';
import type { BrowserWindow, IpcMain, IpcMainInvokeEvent } from 'electron';
import type { AppDialogRequest, AppDialogResult } from '../shared/appDialog.js';

const REQUEST = 'app-dialog:request';
const CANCEL = 'app-dialog:cancel';
const RESOLVED = 'app-dialog:resolved';
const RESPONSE = 'app-dialog:respond';
const LIST = 'app-dialog:list-directory';
type Entry = { readonly name: string; readonly path: string; readonly kind: 'directory' | 'file' };

/** Main-owned request/response bridge for renderer-hosted dialogs. */
export class AppDialogBroker {
  #pending = new Map<string, { owner: BrowserWindow; resolve: (result: AppDialogResult) => void; timer: ReturnType<typeof setTimeout>; onClosed: () => void; kind: AppDialogRequest['kind']; signal?: AbortSignal; onAbort?: () => void }>();
  constructor(private readonly ipc: Pick<IpcMain, 'handle' | 'removeHandler'>,
    private readonly owner: () => BrowserWindow | null,
    private readonly valid: (event: IpcMainInvokeEvent) => boolean) {
    ipc.handle(RESPONSE, (event, id: unknown, result: unknown) => {
      if (!this.valid(event) || typeof id !== 'string') return false;
      const item = this.#pending.get(id);
      if (!item || item.owner.webContents !== event.sender) return false;
      this.#pending.delete(id); clearTimeout(item.timer); item.owner.removeListener('closed', item.onClosed);
      if (item.signal && item.onAbort) item.signal.removeEventListener('abort', item.onAbort);
      item.owner.webContents.send(RESOLVED, id);
      item.resolve(isResult(result) ? result : { response: 0, canceled: true });
      return true;
    });
    ipc.handle(LIST, async (event, requestId: unknown, path: unknown) => {
      const request = typeof requestId === 'string' ? this.#pending.get(requestId) : undefined;
      if (!this.valid(event) || !request || request.kind !== 'picker' || request.owner.webContents !== event.sender
        || typeof path !== 'string' || path.length > 4096 || path.includes('\0')) return { ok: false, entries: [] };
      if (path === '__devflow_drives__') {
        if (process.platform !== 'win32') return { ok: true, path, parent: null, entries: [{ name: '/', path: '/', kind: 'directory' as const }] };
        const roots = Array.from({ length: 26 }, (_, index) => `${String.fromCharCode(65 + index)}:\\`);
        const entries = (await Promise.all(roots.map(async (root) => {
          try { return (await stat(root)).isDirectory() ? { name: root, path: root, kind: 'directory' as const } : null; }
          catch { return null; }
        }))).filter((entry) => entry !== null);
        return { ok: true, path, parent: null, entries };
      }
      if (!isAbsolute(path)) return { ok: false, entries: [] };
      try {
        const current = await realpath(path); const info = await stat(current);
        if (!info.isDirectory()) return { ok: false, entries: [] };
        const names = await readdir(current, { withFileTypes: true });
        const entries: Entry[] = [];
        for (const entry of names.slice(0, 2000)) {
          if (entry.name.startsWith('$') || entry.name === 'System Volume Information') continue;
          const target = join(current, entry.name);
          if (entry.isDirectory()) entries.push({ name: entry.name, path: target, kind: 'directory' });
          else if (entry.isFile()) entries.push({ name: entry.name, path: target, kind: 'file' });
        }
        entries.sort((a, b) => Number(b.kind === 'directory') - Number(a.kind === 'directory') || a.name.localeCompare(b.name));
        return { ok: true, path: current, parent: dirname(current) === current ? null : dirname(current), entries };
      } catch { return { ok: false, entries: [] }; }
    });
  }
  request(owner: BrowserWindow, input: Omit<AppDialogRequest, 'id'>, signal?: AbortSignal): Promise<AppDialogResult> {
    if (owner.isDestroyed() || owner !== this.owner() || this.#pending.size >= 4) return Promise.resolve({ response: 0, canceled: true });
    if (signal?.aborted) return Promise.resolve({ response: 0, canceled: true });
    const id = randomUUID();
    return new Promise((resolve) => {
      const onClosed = () => this.#cancelOwner(owner);
      const onAbort = () => this.#cancel(id);
      const timer = setTimeout(() => this.#cancel(id), 10 * 60_000);
      this.#pending.set(id, { owner, resolve, timer, onClosed, kind: input.kind, signal, onAbort });
      owner.webContents.send(REQUEST, { ...input, id });
      owner.once('closed', onClosed);
      signal?.addEventListener('abort', onAbort, { once: true });
    });
  }
  #cancel(id: string) {
    const item = this.#pending.get(id);
    if (!item) return;
    this.#pending.delete(id); clearTimeout(item.timer); item.owner.removeListener('closed', item.onClosed);
    if (item.signal && item.onAbort) item.signal.removeEventListener('abort', item.onAbort);
    if (!item.owner.isDestroyed()) item.owner.webContents.send(CANCEL, id);
    item.resolve({ response: 0, canceled: true });
  }
  #cancelOwner(owner: BrowserWindow) {
    for (const [id, item] of this.#pending) if (item.owner === owner) {
      clearTimeout(item.timer); this.#pending.delete(id); owner.removeListener('closed', item.onClosed);
      if (item.signal && item.onAbort) item.signal.removeEventListener('abort', item.onAbort);
      item.resolve({ response: 0, canceled: true });
    }
  }
  cancelPending() { for (const id of this.#pending.keys()) this.#cancel(id); }
  close() { this.cancelPending(); this.ipc.removeHandler(RESPONSE); this.ipc.removeHandler(LIST); }
}
function isResult(value: unknown): value is AppDialogResult {
  return Boolean(value && typeof value === 'object' && Number.isInteger((value as AppDialogResult).response)
    && (!('filePaths' in value) || Array.isArray((value as AppDialogResult).filePaths)
      && (value as AppDialogResult).filePaths!.every((path) => typeof path === 'string')));
}
