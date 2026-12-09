import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import { checkContractJson } from './contractJson.js';
import { WorkspaceValidationCodec, WorkspaceValidationError } from './workspaceValidationCodec.js';
import type { WorkspaceValidationConnection } from './workspaceValidationClient.js';
import type { WorkspaceValidationRequest, WorkspaceValidationResult } from '../../shared/workspaceValidation.js';

const channels = ['workspace-validation:get', 'workspace-validation:save'] as const;
const id = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;
export class WorkspaceValidationIpc {
  #renderer = new AbortController();
  #closed = false;
  #pending = 0;
  #saving = false;
  readonly #codec = new WorkspaceValidationCodec();
  constructor(private readonly ipc: Pick<IpcMain, 'handle' | 'removeHandler'>,
    private readonly valid: (event: IpcMainInvokeEvent) => boolean,
    private readonly connection: () => WorkspaceValidationConnection | undefined) {
    for (const channel of channels) ipc.handle(channel, (event, ...args: unknown[]) => this.invoke(event, channel, args));
  }
  resetRenderer(): void { this.#renderer.abort(); this.#renderer = new AbortController(); }
  close(): void { this.#closed = true; this.resetRenderer(); for (const channel of channels) this.ipc.removeHandler(channel); }
  private async invoke(event: IpcMainInvokeEvent, channel: typeof channels[number], args: unknown[]): Promise<WorkspaceValidationResult> {
    if (!this.valid(event) || args.length !== 1) return { ok: false, code: 'VALIDATION_INVALID_REQUEST' };
    const connection = !this.#closed && this.connection();
    if (!connection) return { ok: false, code: 'VALIDATION_UNAVAILABLE' };
    const save = channel === 'workspace-validation:save';
    if (this.#pending >= 4 || save && this.#saving) return { ok: false, code: 'VALIDATION_BUSY' };
    let request: WorkspaceValidationRequest | undefined;
    let workspaceId: string;
    try {
      checkContractJson(args[0], { maxBytes: 1048576, maxDepth: 16, maxNodes: 50000 });
      if (save) {
        const input = args[0] as WorkspaceValidationRequest;
        if (!input || typeof input !== 'object' || Array.isArray(input)
          || Object.keys(input).sort().join(',') !== 'expectedVersion,requestId,scopes,workspaceId') throw new Error();
        this.#codec.encode('ConfigureRequest', { instance_id: 'ipc', workspace_id: input.workspaceId,
          expected_version: input.expectedVersion, idempotency_key: input.requestId, scopes: input.scopes });
        request = structuredClone(input); workspaceId = input.workspaceId;
      } else { if (typeof args[0] !== 'string' || !id.test(args[0])) throw new Error(); workspaceId = args[0]; }
    } catch { return { ok: false, code: 'VALIDATION_INVALID_REQUEST' }; }
    const owner = this.#renderer; this.#pending++; if (save) this.#saving = true;
    try {
      const result = request ? await connection.configure(request, owner.signal) : await connection.get(workspaceId, owner.signal);
      if (this.#closed || owner !== this.#renderer || !this.valid(event) || this.connection() !== connection)
        return { ok: false, code: 'VALIDATION_CANCELLED', uncertain: save };
      return { ok: true, workspaceId, record: result.record };
    } catch (error) {
      const code = error instanceof WorkspaceValidationError ? error.code : 'VALIDATION_UNAVAILABLE';
      return { ok: false, code, uncertain: save && !['VALIDATION_POLICY_VERSION_CONFLICT', 'VALIDATION_POLICY_REQUEST_CONFLICT', 'INVALID_REQUEST', 'WORKSPACE_NOT_AVAILABLE'].includes(code) };
    } finally { this.#pending--; if (save) this.#saving = false; }
  }
}
