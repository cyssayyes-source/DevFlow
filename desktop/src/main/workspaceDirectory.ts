import { randomUUID } from 'node:crypto';
import { lstat, realpath } from 'node:fs/promises';
import { basename, isAbsolute } from 'node:path';
import type { WorkspaceDirectorySelection } from '../shared/workspaceDirectory.js';

interface DirectoryIdentity { readonly path: string; readonly device: bigint; readonly inode: bigint }
interface Selection { readonly view: WorkspaceDirectorySelection; readonly identity: DirectoryIdentity; readonly expires: number }
interface DialogResult { readonly canceled: boolean; readonly filePaths: string[] }
const fail = (): Error => new Error('DIRECTORY_SELECTION_FAILED');

async function identify(path: string): Promise<DirectoryIdentity> {
  if (!isAbsolute(path) || path.length > 4096 || path.includes('\0')) throw fail();
  const canonical = await realpath(path);
  const info = await lstat(canonical, { bigint: true });
  if (!info.isDirectory() || info.isSymbolicLink() || info.ino === 0n || canonical.length > 4096) throw fail();
  if (await realpath(path) !== canonical) throw fail();
  const current = await lstat(canonical, { bigint: true });
  if (!current.isDirectory() || current.isSymbolicLink() || current.dev !== info.dev || current.ino !== info.ino) throw fail();
  return { path: canonical, device: info.dev, inode: info.ino };
}

/** Main owns the selected path. Renderer identifiers cannot select another path. */
export class WorkspaceDirectoryBroker {
  readonly #now: () => number;
  #generation = {};
  #selection: Selection | undefined;
  #pending = false;

  constructor(options: { now?: () => number } = {}) { this.#now = options.now ?? (() => performance.now()); }

  resetRenderer(): void {
    this.#generation = {};
    this.#selection = undefined;
  }

  async select(showDialog: () => Promise<DialogResult>, isCurrent: () => boolean): Promise<WorkspaceDirectorySelection | null> {
    if (this.#pending) return null;
    const generation = this.#generation;
    this.#pending = true;
    try {
      const result = await showDialog();
      if (generation !== this.#generation || !isCurrent()) throw fail();
      if (result.canceled) return null;
      const selectedGeneration = this.#generation = {};
      this.#selection = undefined;
      if (result.filePaths.length !== 1) throw fail();
      const identity = await identify(result.filePaths[0]!);
      if (selectedGeneration !== this.#generation || !isCurrent()) throw fail();
      const view = Object.freeze({ selectionId: randomUUID(), path: identity.path, name: basename(identity.path) || identity.path });
      this.#selection = { view, identity, expires: this.#now() + 300_000 };
      return view;
    } catch { throw fail(); }
    finally { this.#pending = false; }
  }

  /** Trusted registration consumes once; no retry authority survives an unknown POST result. */
  async take(selectionId: unknown): Promise<string> {
    const selected = this.#selection;
    if (this.#pending || !selected || typeof selectionId !== 'string' || selectionId !== selected.view.selectionId) throw fail();
    this.#selection = undefined;
    const generation = this.#generation;
    try {
      if (this.#now() >= selected.expires) throw fail();
      const identity = await identify(selected.identity.path);
      if (generation !== this.#generation || this.#now() >= selected.expires
        || identity.path !== selected.identity.path || identity.device !== selected.identity.device
        || identity.inode !== selected.identity.inode) throw fail();
      return selected.identity.path;
    } catch { throw fail(); }
  }
}
