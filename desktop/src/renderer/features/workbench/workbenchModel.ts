import type { WorkbenchPage, WorkbenchQuery, WorkbenchReadResult } from '../../../shared/workbench.js';

export interface WorkbenchPageState<T> {
  readonly items: readonly T[];
  readonly loading: boolean;
  readonly error: string | null;
  readonly next: boolean;
  readonly previous: boolean;
  readonly page: number;
}

/** Retains one data page and a bounded navigation history, never an entire catalog. */
export class WorkbenchPageModel<T extends { readonly id: string }> {
  readonly #read: (query: WorkbenchQuery) => Promise<WorkbenchReadResult<T>>;
  readonly #listeners = new Set<() => void>();
  #state: WorkbenchPageState<T> = { items: [], loading: false, error: null, next: false, previous: false, page: 1 };
  #cursor: string | null = null;
  #next: string | null = null;
  #history: (string | null)[] = [];
  #recent: string[] = [];
  #generation = 0;

  constructor(read: (query: WorkbenchQuery) => Promise<WorkbenchReadResult<T>>) { this.#read = read; }
  snapshot = (): WorkbenchPageState<T> => this.#state;
  subscribe = (listener: () => void): (() => void) => { this.#listeners.add(listener); return () => { this.#listeners.delete(listener); }; };
  cancel(): void {
    this.#generation += 1;
    this.update({ ...this.#state, loading: false });
  }
  async load(direction: 'first' | 'next' | 'previous' = 'first'): Promise<void> {
    if (direction !== 'first' && (this.#state.loading || (direction === 'next' ? !this.#next : !this.#history.length))) return;
    const generation = ++this.#generation;
    const cursor = direction === 'first' ? null : direction === 'next' ? this.#next : this.#history.at(-1)!;
    this.update({ ...this.#state, loading: true, error: null });
    try {
      const result = await this.#read(cursor === null ? { limit: 50 } : { cursor, limit: 50 });
      if (generation !== this.#generation) return;
      if (!result.ok) {
        this.update({ ...this.#state, loading: false, error: result.code });
        return;
      }
      const value: WorkbenchPage<T> = result.page;
      if (!Array.isArray(value.items) || value.items.length > 100
        || value.items.some((item) => !item || typeof item.id !== 'string')
        || new Set(value.items.map((item) => item.id)).size !== value.items.length
        || (value.next_cursor !== null && (typeof value.next_cursor !== 'string' || !value.next_cursor || value.next_cursor.length > 2048))
        || (value.next_cursor !== null && (value.next_cursor === cursor
          || (direction === 'next' && this.#recent.includes(value.next_cursor))))) throw new Error('Invalid workbench page');
      if (direction === 'next' && value.items.some((item) => this.#state.items.some((old) => old.id === item.id))) throw new Error('Overlapping workbench pages');
      if (direction === 'first') { this.#history = []; this.#recent = []; }
      if (direction === 'next') this.#history = [...this.#history, this.#cursor].slice(-256);
      if (direction === 'previous') { this.#history.pop(); this.#recent = []; }
      if (cursor !== null) this.#recent = [...this.#recent, cursor].slice(-256);
      this.#cursor = cursor;
      this.#next = value.next_cursor;
      this.update({ items: Object.freeze([...value.items]), loading: false, error: null, next: value.next_cursor !== null,
        previous: this.#history.length > 0, page: direction === 'first' ? 1 : this.#state.page + (direction === 'next' ? 1 : -1) });
    } catch {
      if (generation === this.#generation) this.update({ ...this.#state, loading: false, error: 'WORKBENCH_READ_FAILED' });
    }
  }
  private update(state: WorkbenchPageState<T>): void { this.#state = Object.freeze(state); for (const listener of this.#listeners) listener(); }
}

export const serverDraftKey = 'devflow.workbench.server-drafts.v1';
const draftLimit = 20_000;
const storageLimit = 1_000_000;
export interface SessionDraft { readonly sessionId: string; readonly text: string }
export function readSessionDrafts(value: string | null): readonly SessionDraft[] {
  if (value === null) return [];
  if (value.length > storageLimit) throw new Error('DRAFT_STORAGE_INVALID');
  const entries: unknown = JSON.parse(value);
  if (!Array.isArray(entries) || entries.length > 100) throw new Error('DRAFT_STORAGE_INVALID');
  const ids = new Set<string>();
  return entries.map((entry: unknown) => {
    if (!entry || typeof entry !== 'object' || Array.isArray(entry)) throw new Error('DRAFT_STORAGE_INVALID');
    const item = entry as Record<string, unknown>;
    if (Object.keys(item).length !== 2 || typeof item.sessionId !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(item.sessionId)
      || typeof item.text !== 'string' || item.text.length > draftLimit || item.text.includes('\0') || ids.has(item.sessionId)) throw new Error('DRAFT_STORAGE_INVALID');
    ids.add(item.sessionId);
    return { sessionId: item.sessionId, text: item.text };
  });
}
export function updateSessionDraft(entries: readonly SessionDraft[], sessionId: string, text: string): readonly SessionDraft[] {
  if (text.length > draftLimit || text.includes('\0')) throw new Error('DRAFT_LIMIT');
  const next = [...entries.filter((entry) => entry.sessionId !== sessionId), ...(text ? [{ sessionId, text }] : [])];
  if (next.length > 100 || JSON.stringify(next).length > storageLimit) throw new Error('DRAFT_STORAGE_FULL');
  return next;
}
