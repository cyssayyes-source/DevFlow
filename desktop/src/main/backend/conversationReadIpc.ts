import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import type { MessageView, RunSelection, RunSnapshotView } from '../../shared/runProjection.js';
import type { SessionMessageQuery, WorkbenchPage } from '../../shared/workbench.js';
import { checkContractJson } from './contractJson.js';
import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { BackendHttpError, type BackendHttpTransport, type BackendRequest } from './httpTransport.js';
import { LogicalObservationCodec } from './logicalObservationCodec.js';

type Connection = Pick<BackendHttpTransport, 'request' | 'observationProtocol'>;
const channels = ['conversation:list-messages', 'conversation:get-run'] as const;
const identifier = (value: unknown): value is string => typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(value);
const failure = (code: string) => ({ ok: false as const, code });
const codecFor = (connection: Connection) => connection.observationProtocol !== 'frozen-v2'
  ? new LogicalObservationCodec(connection.observationProtocol) : new FrozenV2BackendContractCodec();

/** Independent bounded reads preserve the current Run's single live observation owner. */
export class ConversationReadIpc {
  #renderer = new AbortController();
  #pending = 0;
  #closed = false;

  constructor(private readonly ipc: Pick<IpcMain, 'handle' | 'removeHandler'>,
    private readonly valid: (event: IpcMainInvokeEvent) => boolean,
    private readonly primary: () => Connection | undefined,
    private readonly legacy: () => Connection | undefined) {
    for (const channel of channels) ipc.handle(channel, (event, ...args: unknown[]) => this.read(event, channel, args));
  }

  resetRenderer(): void { this.#renderer.abort(); this.#renderer = new AbortController(); }
  close(): void {
    this.#closed = true;
    this.resetRenderer();
    for (const channel of channels) this.ipc.removeHandler(channel);
  }

  private async read(event: IpcMainInvokeEvent, channel: typeof channels[number], args: unknown[]) {
    if (!this.valid(event) || args.length !== 1) return failure('CONVERSATION_INVALID_REQUEST');
    let request: BackendRequest;
    let selection: RunSelection | undefined;
    try {
      checkContractJson(args[0]);
      const value = args[0];
      if (!value || typeof value !== 'object' || Array.isArray(value)) return failure('CONVERSATION_INVALID_REQUEST');
      if (channel === 'conversation:list-messages') {
        const query = value as SessionMessageQuery;
        if (Object.keys(query).some((key) => !['sessionId', 'cursor', 'limit'].includes(key)) || !identifier(query.sessionId)
          || ('cursor' in query && !identifier(query.cursor))) {
          return failure('CONVERSATION_INVALID_REQUEST');
        }
        const { sessionId, ...page } = query;
        request = { operation: 'listMessages', id: sessionId, query: page };
      } else {
        if (Object.keys(value).length !== 3 || !['runId', 'sessionId', 'workspaceId'].every((key) => identifier((value as Record<string, unknown>)[key]))) {
          return failure('CONVERSATION_INVALID_REQUEST');
        }
        selection = structuredClone(value) as RunSelection;
        request = { operation: 'getRun', id: selection.runId };
      }
      new FrozenV2BackendContractCodec().validateRequest(request);
    } catch { return failure('CONVERSATION_INVALID_REQUEST'); }
    const primary = !this.#closed && this.primary();
    if (!primary) return failure('CONVERSATION_UNAVAILABLE');
    if (this.#pending >= 2) return failure('CONVERSATION_BUSY');
    const owner = this.#renderer;
    const signal = AbortSignal.any([owner.signal, AbortSignal.timeout(15_000)]);
    const legacy = this.legacy();
    this.#pending += 1;
    try {
      let connection = primary;
      let response;
      try { response = await connection.request(request, { signal }); }
      catch (error) {
        if (signal.aborted || !selection || !legacy || legacy === primary || !(error instanceof BackendHttpError) || error.status !== 409) throw error;
        codecFor(connection).validateResponse('getRun', error.status, error.body);
        if ((error.body as { error: { code: string } }).error.code !== 'RUN_OBSERVATION_PROTOCOL_MISMATCH') throw error;
        connection = legacy;
        response = await connection.request(request, { signal });
      }
      codecFor(connection).validateResponse(request.operation, response.status, response.body);
      if (signal.aborted || this.#closed || owner !== this.#renderer || !this.valid(event)
        || this.primary() !== primary || (connection === legacy && this.legacy() !== legacy)) return failure('CONVERSATION_CANCELLED');
      if (selection) {
        const snapshot = response.body as RunSnapshotView;
        if (snapshot.run.id !== selection.runId || snapshot.run.session_id !== selection.sessionId
          || snapshot.run.workspace_id !== selection.workspaceId) return failure('CONVERSATION_OWNER_MISMATCH');
        return { ok: true as const, snapshot: structuredClone(snapshot) };
      }
      const page = response.body as WorkbenchPage<MessageView>;
      const query = args[0] as SessionMessageQuery;
      if (page.items.length > (query.limit ?? 50) || page.items.some((message) => message.session_id !== query.sessionId)
        || (page.next_cursor !== null && page.next_cursor === query.cursor)) return failure('CONVERSATION_OWNER_MISMATCH');
      return { ok: true as const, page: structuredClone(page) };
    } catch { return failure(signal.aborted ? 'CONVERSATION_CANCELLED' : 'CONVERSATION_READ_FAILED'); }
    finally { this.#pending -= 1; }
  }
}
