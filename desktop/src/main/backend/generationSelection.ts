import { randomUUID } from 'node:crypto';
import type { SessionView, WorkspaceView, WorkbenchPage } from '../../shared/workbench.js';
import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { GenerationError } from './generationCodec.js';
import { freezeLifecycle } from './lifecycleCodec.js';
import { validateWorkspacePage } from './workbenchCodec.js';
import type { WorkbenchConnection } from './workbenchIpc.js';

export interface GenerationSelectionOwner {
  readonly instanceId: string;
  readonly document: object;
  readonly connection: WorkbenchConnection;
}
export interface GenerationSelectionContext {
  readonly workspaceId: string;
  readonly sessionId: string;
  readonly canonicalRoot: string;
  readonly confirmationScope: string;
}
export interface SelectedGenerationWorkspace {
  readonly workspace: WorkspaceView;
  readonly session: SessionView;
  readonly context: GenerationSelectionContext;
}
interface Selection {
  readonly owner: GenerationSelectionOwner;
  readonly value: SelectedGenerationWorkspace;
}
const identifier = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;
function fail(code: string): never { throw new GenerationError(code); }

/** Resolve renderer-selected IDs through the original main-owned authenticated connection. */
export class GenerationWorkspaceSelection {
  readonly #codec = new FrozenV2BackendContractCodec();
  #selection: Selection | undefined;
  #pending: AbortController | undefined;
  #revision = 0;
  #closed = false;

  constructor(private readonly owner: () => GenerationSelectionOwner | null,
    private readonly invalidated: () => void) {}

  current(): SelectedGenerationWorkspace | null {
    const selected = this.#selection;
    return !this.#closed && selected && this.matches(selected.owner) ? selected.value : null;
  }

  async select(workspaceId: string, sessionId: string): Promise<SelectedGenerationWorkspace> {
    if (this.#closed) fail('GENERATION_CLOSED');
    if (!identifier.test(workspaceId) || !identifier.test(sessionId)) fail('GENERATION_SELECTION_INVALID');
    const observed = this.owner();
    if (!observed) fail('GENERATION_UNAVAILABLE');
    const original = { ...observed };
    this.invalidate();
    const revision = this.#revision;
    const controller = new AbortController();
    this.#pending = controller;
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]);
    try {
      const workspace = await this.find<WorkspaceView>('workspace', workspaceId, original, revision, signal);
      const session = await this.find<SessionView>('session', sessionId, original, revision, signal);
      this.unchanged(original, revision, signal);
      if (session.workspace_id !== workspace.id || session.archived_at !== null) fail('GENERATION_SELECTION_INVALID');
      const value = freezeLifecycle({ workspace, session, context: {
        workspaceId: workspace.id, sessionId: session.id, canonicalRoot: workspace.canonical_root,
        confirmationScope: randomUUID(),
      } });
      this.#selection = { owner: original, value };
      return value;
    } finally { if (this.#pending === controller) this.#pending = undefined; }
  }

  invalidate(): void {
    this.#revision += 1;
    this.#selection = undefined;
    this.#pending?.abort();
    this.invalidated();
  }
  close(): void { this.#closed = true; this.invalidate(); }

  private matches(original: GenerationSelectionOwner): boolean {
    const current = this.owner();
    return current?.instanceId === original.instanceId && current.document === original.document
      && current.connection === original.connection;
  }
  private unchanged(original: GenerationSelectionOwner, revision: number, signal: AbortSignal): void {
    if (this.#closed || signal.aborted || revision !== this.#revision || !this.matches(original)) {
      fail('GENERATION_SELECTION_CHANGED');
    }
  }
  private async find<T extends WorkspaceView | SessionView>(kind: 'workspace' | 'session', id: string,
    original: GenerationSelectionOwner, revision: number, signal: AbortSignal): Promise<T> {
    let cursor: string | undefined;
    const cursors = new Set<string>();
    for (let pageIndex = 0; pageIndex < 64; pageIndex += 1) {
      this.unchanged(original, revision, signal);
      const query = { limit: 100, ...(cursor === undefined ? {} : { cursor }) };
      let page: WorkbenchPage<WorkspaceView | SessionView>;
      if (kind === 'workspace') {
        page = await original.connection.listWorkspaces(query, { signal });
        validateWorkspacePage(page);
      } else {
        const response = await original.connection.request({ operation: 'listSessions', query }, { signal });
        if (response.status !== 200) fail('GENERATION_SELECTION_INVALID');
        this.#codec.validateResponse('listSessions', 200, response.body);
        page = response.body as WorkbenchPage<SessionView>;
      }
      this.unchanged(original, revision, signal);
      const item = page.items.find((value) => value.id === id);
      if (item) return freezeLifecycle(structuredClone(item)) as T;
      if (page.next_cursor === null) fail('GENERATION_SELECTION_NOT_FOUND');
      if (cursors.has(page.next_cursor)) fail('GENERATION_SELECTION_LIMIT');
      cursors.add(page.next_cursor);
      cursor = page.next_cursor;
    }
    return fail('GENERATION_SELECTION_LIMIT');
  }
}
