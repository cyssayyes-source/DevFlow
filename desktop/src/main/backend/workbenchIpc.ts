import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import { createHash } from 'node:crypto';
import { normalize } from 'node:path';
import { WorkspaceDirectoryBroker } from '../workspaceDirectory.js';
import { checkContractJson } from './contractJson.js';
import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { BackendHttpError, type BackendHttpTransport } from './httpTransport.js';
import type { SessionView, WorkspaceView, WorkbenchQuery, WorkbenchCreateResult } from '../../shared/workbench.js';

export type WorkbenchConnection = Pick<BackendHttpTransport, 'request' | 'listWorkspaces'>;
interface Entry {
  readonly fingerprint: string;
  readonly connection: WorkbenchConnection;
  readonly task: Promise<WorkbenchCreateResult<WorkspaceView | SessionView>>;
}
const readChannels = ['workbench:list-workspaces', 'workbench:list-sessions'] as const;
const createChannels = ['workbench:create-workspace', 'workbench:create-session'] as const;
const id = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;
const failure = (code: string) => ({ outcome: 'not_sent' as const, code });
const rootKey = (root: string) => process.platform === 'win32' ? normalize(root).toLowerCase() : normalize(root);

/** Only concrete metadata operations cross IPC; connection and paths remain in main. */
export class WorkbenchIpc {
  readonly #entries = new Map<string, Entry>();
  readonly #codec = new FrozenV2BackendContractCodec();
  #renderer = new AbortController();
  #pending = 0;
  #createPending = 0;
  #creating = false;
  #closed = false;

  constructor(private readonly ipc: Pick<IpcMain, 'handle' | 'removeHandler'>,
    private readonly valid: (event: IpcMainInvokeEvent) => boolean,
    private readonly directory: WorkspaceDirectoryBroker,
    private readonly connection: (write: boolean) => WorkbenchConnection | undefined) {
    for (const channel of readChannels) ipc.handle(channel, (event, ...args: unknown[]) => this.read(event, channel, args));
    for (const channel of createChannels) ipc.handle(channel, (event, ...args: unknown[]) => this.create(event, channel, args));
  }

  resetRenderer(): void { this.#renderer.abort(); this.#renderer = new AbortController(); }
  close(): void {
    this.#closed = true;
    this.resetRenderer();
    for (const channel of [...readChannels, ...createChannels]) this.ipc.removeHandler(channel);
  }

  private async read(event: IpcMainInvokeEvent, channel: typeof readChannels[number], args: unknown[]) {
    if (!this.valid(event) || args.length !== 1) return { ok: false, code: 'WORKBENCH_INVALID_REQUEST' };
    const connection = !this.#closed && this.connection(false);
    if (!connection) return { ok: false, code: 'WORKBENCH_UNAVAILABLE' };
    if (this.#pending >= 4) return { ok: false, code: 'WORKBENCH_BUSY' };
    const owner = this.#renderer;
    this.#pending += 1;
    try {
      const query = args[0];
      checkContractJson(query);
      // The independent discovery operation shares the frozen page-query bounds.
      this.#codec.validateRequest({ operation: 'listSessions', query: query as WorkbenchQuery });
      const page = channel === 'workbench:list-workspaces'
        ? await connection.listWorkspaces(query as WorkbenchQuery, { signal: owner.signal })
        : (await connection.request({ operation: 'listSessions', query: query as WorkbenchQuery }, { signal: owner.signal })).body;
      if (this.#closed || owner !== this.#renderer || !this.valid(event) || this.connection(false) !== connection) {
        return { ok: false, code: 'WORKBENCH_CANCELLED' };
      }
      return { ok: true, page };
    } catch (error) {
      const code = this.errorCode(error, 'listSessions') ?? 'WORKBENCH_READ_FAILED';
      return { ok: false, code };
    } finally { this.#pending -= 1; }
  }

  private async create(event: IpcMainInvokeEvent, channel: typeof createChannels[number], args: unknown[]) {
    if (this.#closed) return failure('WORKBENCH_UNAVAILABLE');
    if (this.#createPending >= 8) return failure('WORKBENCH_BUSY');
    this.#createPending += 1;
    try { return await this.submit(event, channel, args); }
    finally { this.#createPending -= 1; }
  }

  private async submit(event: IpcMainInvokeEvent, channel: typeof createChannels[number], args: unknown[]) {
    if (!this.valid(event) || args.length !== 1) return failure('WORKBENCH_INVALID_REQUEST');
    let request: Record<string, string>;
    let fingerprint: string;
    try {
      checkContractJson(args[0]);
      const value = args[0];
      if (!value || typeof value !== 'object' || Array.isArray(value)) return failure('WORKBENCH_INVALID_REQUEST');
      request = value as Record<string, string>;
      const workspace = channel === 'workbench:create-workspace';
      const expected = workspace ? ['requestId', 'selectionId', 'name'] : ['requestId', 'workspaceId', 'title'];
      if (Object.keys(request).length !== 3 || Object.keys(request).some((key) => !expected.includes(key))
        || !expected.every((key) => typeof request[key] === 'string') || !id.test(request.requestId!)) return failure('WORKBENCH_INVALID_REQUEST');
      if (workspace ? !id.test(request.selectionId!) : !id.test(request.workspaceId!)) return failure('WORKBENCH_INVALID_REQUEST');
      const text = workspace ? request.name! : request.title!;
      if (!text.trim() || text.includes('\0')) return failure('WORKBENCH_INVALID_REQUEST');
      this.#codec.validateRequest(workspace ? { operation: 'createWorkspace', body: { name: text, root: 'selected' } }
        : { operation: 'createSession', body: { workspace_id: request.workspaceId, title: text } });
      request = { ...request };
      fingerprint = createHash('sha256').update(JSON.stringify([channel, ...expected.map((key) => request[key])])).digest('hex');
    } catch { return failure('WORKBENCH_INVALID_REQUEST'); }
    let entry = this.#entries.get(request.requestId!);
    if (entry && entry.fingerprint !== fingerprint) return failure('WORKBENCH_REQUEST_REUSED');
    const connection = !this.#closed && this.connection(true);
    if (!connection || (entry && entry.connection !== connection)) return failure('WORKBENCH_UNAVAILABLE');
    const owner = this.#renderer;
    if (!entry) {
      if (this.#creating) return failure('WORKBENCH_BUSY');
      // Retain uncertain results. A new renderer cannot accidentally replay an old POST.
      if (this.#entries.size >= 256) return failure('WORKBENCH_HISTORY_FULL');
      this.#creating = true;
      const task = this.dispatch(event, channel, request, owner, connection).finally(() => { this.#creating = false; });
      entry = { fingerprint, connection, task };
      this.#entries.set(request.requestId!, entry);
    }
    const result = await entry.task;
    if (result.outcome === 'not_sent' && this.#entries.get(request.requestId!) === entry) this.#entries.delete(request.requestId!);
    // Each waiter owns its delivery, including a waiter for an already cached receipt.
    if (this.#closed || owner !== this.#renderer || !this.valid(event) || this.connection(true) !== connection) {
      return result.outcome === 'not_sent' ? result : { outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' };
    }
    return result;
  }

  private async dispatch(event: IpcMainInvokeEvent, channel: typeof createChannels[number], request: Record<string, string>,
    owner: AbortController, connection: WorkbenchConnection): Promise<WorkbenchCreateResult<WorkspaceView | SessionView>> {
    let sent = false;
    try {
      const workspace = channel === 'workbench:create-workspace';
      const root = workspace ? await this.directory.take(request.selectionId) : undefined;
      const body = workspace ? { name: request.name, root }
        : { workspace_id: request.workspaceId, title: request.title };
      if (this.#closed || owner !== this.#renderer || !this.valid(event) || this.connection(true) !== connection) return failure('WORKBENCH_CANCELLED');
      sent = true;
      const response = await connection.request(workspace ? { operation: 'createWorkspace', body } : { operation: 'createSession', body }, { signal: owner.signal });
      const value = response.body as WorkspaceView | SessionView;
      if (workspace ? (value as WorkspaceView).name !== request.name || rootKey((value as WorkspaceView).canonical_root) !== rootKey(root!)
        : (value as SessionView).workspace_id !== request.workspaceId || (value as SessionView).title !== request.title) {
        return { outcome: 'unknown', code: 'WORKBENCH_RESPONSE_MISMATCH' };
      }
      return { outcome: 'accepted', value };
    } catch (error) {
      if (!sent) return failure('WORKBENCH_SELECTION_INVALID');
      const code = this.errorCode(error, channel === 'workbench:create-workspace' ? 'createWorkspace' : 'createSession');
      if (error instanceof BackendHttpError && error.status < 500 && code) return { outcome: 'rejected', code };
      return { outcome: 'unknown', code: 'WORKBENCH_OUTCOME_UNKNOWN' };
    }
  }

  private errorCode(error: unknown, operation: 'listSessions' | 'createWorkspace' | 'createSession'): string | undefined {
    if (!(error instanceof BackendHttpError)) return undefined;
    try {
      this.#codec.validateResponse(operation, error.status, error.body);
      return (error.body as { error: { code: string } }).error.code;
    } catch { return undefined; }
  }
}
