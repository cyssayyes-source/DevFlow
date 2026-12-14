import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import { BackendHttpError, BackendTransportError, type BackendHttpTransport, type SkillSourceManagementRequest } from './httpTransport.js';
import type { SkillSourceDirectorySelection, SkillSourceReply } from '../../shared/skillSources.js';
import { WorkspaceDirectoryBroker } from '../workspaceDirectory.js';

const channels = ['skill-sources:select-directory', 'skill-sources:manage'] as const;
const identifier = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;
const sourceIdentifier = /^[A-Za-z0-9_-]{1,64}$/;
const failure = (code: string): SkillSourceReply => ({ ok: false, code });
const isObject = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value);

/** Folder paths stay in main and are consumed once before the authenticated backend call. */
export class SkillSourcesIpc {
  #renderer = new AbortController();
  #closed = false;
  #pending = 0;

  constructor(private readonly ipc: Pick<IpcMain, 'handle' | 'removeHandler'>,
    private readonly valid: (event: IpcMainInvokeEvent) => boolean,
    private readonly directories: WorkspaceDirectoryBroker,
    private readonly showDirectoryDialog: (event: IpcMainInvokeEvent) => Promise<{ canceled: boolean; filePaths: string[] }>,
    private readonly transport: () => BackendHttpTransport | undefined) {
    ipc.handle(channels[0], (event, ...args: unknown[]) => this.select(event, args));
    ipc.handle(channels[1], (event, ...args: unknown[]) => this.manage(event, args));
  }

  resetRenderer(): void {
    this.#renderer.abort();
    this.#renderer = new AbortController();
    this.directories.resetRenderer();
  }

  close(): void {
    this.#closed = true;
    this.resetRenderer();
    for (const channel of channels) this.ipc.removeHandler(channel);
  }

  private async select(event: IpcMainInvokeEvent, args: unknown[]): Promise<SkillSourceDirectorySelection | null> {
    if (this.#closed || !this.valid(event) || args.length) throw new Error('SKILL_SOURCE_INVALID_REQUEST');
    if (!this.transport()) throw new Error('SKILL_SOURCE_UNAVAILABLE');
    const selected = await this.directories.select(
      () => this.showDirectoryDialog(event),
      () => !this.#closed && this.valid(event));
    if (selected === null) return null;
    return Object.freeze({ selectionId: selected.selectionId, name: selected.name });
  }

  private async manage(event: IpcMainInvokeEvent, args: unknown[]): Promise<SkillSourceReply> {
    if (this.#closed || !this.valid(event) || args.length !== 1 || this.#pending >= 8) return failure('SKILL_SOURCE_INVALID_REQUEST');
    const connection = this.transport();
    if (!connection) return failure('SKILL_SOURCE_UNAVAILABLE');
    const owner = this.#renderer;
    this.#pending += 1;
    try {
      const value = args[0];
      if (!isObject(value) || typeof value.operation !== 'string') return failure('SKILL_SOURCE_INVALID_REQUEST');
      let request: SkillSourceManagementRequest;
      if (value.operation === 'list') {
        if (Object.keys(value).some((key) => !['operation', 'workspaceId', 'includeDisabled'].includes(key))
          || !(value.workspaceId === null || typeof value.workspaceId === 'string' && identifier.test(value.workspaceId))
          || value.includeDisabled !== undefined && typeof value.includeDisabled !== 'boolean'
          || !Object.hasOwn(value, 'workspaceId')) return failure('SKILL_SOURCE_INVALID_REQUEST');
        request = { operation: 'listSkillSources', workspace_id: value.workspaceId as string | null,
          include_disabled: value.includeDisabled === true };
      } else if (value.operation === 'register') {
        if (Object.keys(value).length !== 6 || typeof value.selectionId !== 'string'
          || !identifier.test(value.selectionId) || typeof value.sourceId !== 'string'
          || !sourceIdentifier.test(value.sourceId) || (value.scope !== 'user' && value.scope !== 'workspace')
          || !(value.workspaceId === null || typeof value.workspaceId === 'string' && identifier.test(value.workspaceId))
          || value.scope === 'user' && value.workspaceId !== null
          || value.scope === 'workspace' && value.workspaceId === null
          || !(value.expectedVersion === null || Number.isSafeInteger(value.expectedVersion)
            && (value.expectedVersion as number) >= 1)) return failure('SKILL_SOURCE_INVALID_REQUEST');
        const rootPath = await this.directories.take(value.selectionId);
        if (this.#closed || owner !== this.#renderer || !this.valid(event) || this.transport() !== connection) {
          return failure('SKILL_SOURCE_CANCELLED');
        }
        request = { operation: 'registerSkillSource', source_id: value.sourceId, scope: value.scope,
          workspace_id: value.workspaceId as string | null, root_path: rootPath,
          expected_version: value.expectedVersion as number | null };
      } else if (value.operation === 'setEnabled') {
        if (Object.keys(value).length !== 4 || typeof value.sourceId !== 'string'
          || !sourceIdentifier.test(value.sourceId) || typeof value.enabled !== 'boolean'
          || !Number.isSafeInteger(value.expectedVersion) || (value.expectedVersion as number) < 1) {
          return failure('SKILL_SOURCE_INVALID_REQUEST');
        }
        request = { operation: 'setSkillSourceEnabled', source_id: value.sourceId,
          enabled: value.enabled, expected_version: value.expectedVersion as number };
      } else return failure('SKILL_SOURCE_INVALID_REQUEST');
      const result = await connection.manageSkillSources(request, { signal: owner.signal });
      if (this.#closed || owner !== this.#renderer || !this.valid(event) || this.transport() !== connection) {
        return failure('SKILL_SOURCE_CANCELLED');
      }
      return result.sources ? { ok: true, sources: result.sources } : { ok: true, source: result.source! };
    } catch (error) {
      if (error instanceof BackendHttpError && isObject(error.body) && typeof error.body.error_code === 'string') {
        return failure(error.body.error_code);
      }
      if (error instanceof BackendTransportError) return failure(error.code);
      return failure('SKILL_SOURCE_FAILED');
    } finally { this.#pending -= 1; }
  }
}
