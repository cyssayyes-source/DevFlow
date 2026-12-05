import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import type { InputPageView, RunSnapshotView, RunStoreState } from '../../shared/runProjection.js';
import type { RunCollection, RunPage, RunPageRequest, RunPageResult } from '../../shared/runPages.js';
import { BackendHttpError, type BackendHttpTransport, type BackendRequest } from './httpTransport.js';
import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { checkContractJson } from './contractJson.js';

interface Position { runId: string; version: number; sequence: number; page: number; cursor: string | null }
const channel = 'backend:read-run-page';
function valid(value: unknown): value is RunPageRequest {
  try { checkContractJson(value); } catch { return false; }
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const request = value as Record<string, unknown>;
  return Object.keys(request).length === 6 && Object.keys(request).every((key) => ['runId', 'version', 'sequence', 'collection', 'direction', 'page'].includes(key))
    && typeof request.runId === 'string' && /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(request.runId)
    && ['version', 'sequence', 'page'].every((key) => Number.isSafeInteger(request[key]) && (request[key] as number) >= (key === 'version' ? 1 : 0))
    && ['messages', 'inputs', 'tools', 'changes', 'validation'].includes(request.collection as string)
    && ['first', 'next'].includes(request.direction as string) && (request.direction !== 'first' || request.page === 0);
}
function pageItems(snapshot: RunSnapshotView, collection: RunCollection): Pick<RunPage, 'items'> & { cursor: string | null } {
  if (collection === 'messages') return { items: snapshot.messages.items, cursor: snapshot.messages.next_cursor };
  if (collection === 'inputs') return { items: snapshot.inputs.items,
    cursor: snapshot.inputs.next_after_input_seq === null ? null : String(snapshot.inputs.next_after_input_seq) };
  if (collection === 'validation') return { items: snapshot.validation_records, cursor: snapshot.next_validation_cursor };
  return { items: snapshot[collection], cursor: collection === 'tools' ? snapshot.next_tools_cursor : snapshot.next_changes_cursor };
}

/** Paging requests never accept renderer cursors. Each page belongs to one selected Run snapshot. */
export class RunPageIpc {
  readonly #positions = new Map<RunCollection, Position>();
  readonly #pending = new Set<RunCollection>();
  readonly #codec = new FrozenV2BackendContractCodec();
  #renderer = new AbortController();
  #transport: Pick<BackendHttpTransport, 'request'> | undefined;
  #closed = false;
  constructor(private readonly ipc: Pick<IpcMain, 'handle' | 'removeHandler'>,
    private readonly validSender: (event: IpcMainInvokeEvent) => boolean,
    private readonly state: () => RunStoreState | undefined) {
    ipc.handle(channel, (event, ...args: unknown[]) => this.read(event, args));
  }
  bind(transport: Pick<BackendHttpTransport, 'request'>): void {
    if (this.#closed || this.#transport) throw new Error('RUN_PAGE_BINDING_EXISTS');
    this.#transport = transport;
  }
  resetRenderer(): void {
    this.#renderer.abort();
    this.#positions.clear();
    if (!this.#closed) this.#renderer = new AbortController();
  }
  close(): void { this.#closed = true; this.resetRenderer(); this.#transport = undefined; this.ipc.removeHandler(channel); }
  private matches(request: RunPageRequest): boolean {
    const state = this.state();
    return Boolean(state?.snapshot && !state.stale && state.selection.runId === request.runId
      && state.snapshot.run.id === request.runId && state.snapshot.run.version === request.version
      && state.snapshot.run.last_event_seq === request.sequence);
  }
  private async read(event: IpcMainInvokeEvent, args: unknown[]): Promise<RunPageResult> {
    if (!this.validSender(event) || args.length !== 1 || !valid(args[0])) return { ok: false, code: 'RUN_PAGE_INVALID' };
    const request = structuredClone(args[0]);
    if (this.#closed || !this.#transport) return { ok: false, code: 'RUN_PAGE_UNAVAILABLE' };
    if (!this.matches(request)) return { ok: false, code: 'RUN_PAGE_CHANGED' };
    if (this.#pending.size >= 2 || this.#pending.has(request.collection)) return { ok: false, code: 'RUN_PAGE_BUSY' };
    const snapshot = this.state()!.snapshot!;
    const original = pageItems(snapshot, request.collection);
    const previous = this.#positions.get(request.collection);
    const same = previous?.runId === request.runId && previous.version === request.version && previous.sequence === request.sequence;
    const position = same ? previous : { runId: request.runId, version: request.version, sequence: request.sequence, page: 0, cursor: original.cursor };
    if (request.direction === 'next' && request.page !== position.page) return { ok: false, code: 'RUN_PAGE_CHANGED' };
    if (request.direction === 'next' && position.cursor === null) return { ok: false, code: 'RUN_PAGE_END' };
    const renderer = this.#renderer;
    const signal = AbortSignal.any([renderer.signal, AbortSignal.timeout(15_000)]);
    this.#pending.add(request.collection);
    try {
      let result = original;
      let index = 0;
      if (request.direction === 'next') {
        index = position.page + 1;
        if (!Number.isSafeInteger(index)) return { ok: false, code: 'RUN_PAGE_END' };
        const query = request.collection === 'tools' ? { tools_cursor: position.cursor! }
          : request.collection === 'changes' ? { changes_cursor: position.cursor! } : { validation_cursor: position.cursor! };
        const input: BackendRequest = request.collection === 'messages'
          ? { operation: 'listMessages', id: snapshot.run.session_id, query: { cursor: position.cursor!, limit: 50 } }
          : request.collection === 'inputs'
            ? { operation: 'listInputs', id: request.runId, query: { after_input_seq: Number(position.cursor), limit: 50 } }
            : { operation: 'getRun', id: request.runId, query: { ...query, limit: 50 } };
        const response = await this.#transport.request(input, { signal });
        this.#codec.validateResponse(input.operation, response.status, response.body);
        let observed: RunSnapshotView;
        if (request.collection === 'messages' || request.collection === 'inputs') {
          if (request.collection === 'messages') {
            const messages = response.body as RunSnapshotView['messages'];
            if (messages.items.some((message) => message.session_id !== snapshot.run.session_id)) throw new Error('Invalid message owner');
            // Session pages can contain other Runs. Keep only this Run, but advance the original session cursor.
            result = { items: messages.items.filter((message) => message.run_id === request.runId), cursor: messages.next_cursor };
          } else {
            const inputs = response.body as InputPageView;
            this.validateInputRange(inputs, snapshot, Number(position.cursor));
            result = { items: inputs.items, cursor: inputs.next_after_input_seq === null ? null : String(inputs.next_after_input_seq) };
          }
          const check = await this.#transport.request({ operation: 'getRun', id: request.runId }, { signal });
          this.#codec.validateResponse('getRun', check.status, check.body);
          observed = check.body as RunSnapshotView;
          this.#codec.validateResponse('getRun', 200, request.collection === 'messages'
            ? { ...observed, messages: { items: result.items, next_cursor: result.cursor } }
            : { ...observed, inputs: response.body });
        } else {
          observed = response.body as RunSnapshotView;
          result = pageItems(observed, request.collection);
        }
        if (observed.run.id !== snapshot.run.id || observed.run.session_id !== snapshot.run.session_id
          || observed.run.workspace_id !== snapshot.run.workspace_id || observed.run.version !== request.version
          || observed.run.last_event_seq !== request.sequence) return { ok: false, code: 'RUN_PAGE_CHANGED' };
        if (result.cursor !== null && result.cursor === position.cursor) throw new Error('Repeated cursor');
      }
      if (request.collection === 'inputs' && request.direction === 'first') this.validateInputRange(snapshot.inputs, snapshot, 0);
      if (signal.aborted || renderer !== this.#renderer || !this.validSender(event)) return { ok: false, code: 'RUN_PAGE_INTERRUPTED' };
      if (!this.matches(request)) return { ok: false, code: 'RUN_PAGE_CHANGED' };
      this.#positions.set(request.collection, { runId: request.runId, version: request.version, sequence: request.sequence, page: index, cursor: result.cursor });
      return { ok: true, value: { runId: request.runId, version: request.version, sequence: request.sequence,
        collection: request.collection, page: index, hasMore: result.cursor !== null, items: structuredClone(result.items) } as RunPage };
    } catch (error) {
      return { ok: false, code: signal.aborted ? 'RUN_PAGE_INTERRUPTED'
        : error instanceof BackendHttpError && [409, 410].includes(error.status) ? 'RUN_PAGE_CHANGED' : 'RUN_PAGE_FAILED' };
    } finally { this.#pending.delete(request.collection); }
  }
  private validateInputRange(inputs: InputPageView, snapshot: RunSnapshotView, after: number): void {
    if (['received_input_seq', 'applied_input_seq', 'context_revision'].some((key) =>
      inputs[key as keyof InputPageView] !== snapshot.run[key]) || inputs.items.some((item) => item.run_id !== snapshot.run.id)
      || (after < inputs.received_input_seq ? inputs.items[0]?.input_seq !== after + 1 : inputs.items.length !== 0)) {
      throw new Error('Invalid input range');
    }
  }
}
