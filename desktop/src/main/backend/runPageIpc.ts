import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import type { ArtifactPageView, CurrentValidationView, InputPageView, RunSelection, RunSnapshotView, RunStoreState } from '../../shared/runProjection.js';
import type { RunCollection, RunPage, RunPageRequest, RunPageResult } from '../../shared/runPages.js';
import { BackendHttpError, type BackendHttpTransport, type BackendRequest } from './httpTransport.js';
import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { LogicalObservationCodec } from './logicalObservationCodec.js';
import { checkContractJson } from './contractJson.js';

interface Position { runId: string; version: number; sequence: number; page: number; cursor: string | null; selection: RunSelection }
type PageTransport = Pick<BackendHttpTransport, 'request'> & Partial<Pick<BackendHttpTransport, 'observationProtocol'>>;
type PageConnection = PageTransport | (() => PageTransport | undefined);
const channel = 'backend:read-run-page';
function valid(value: unknown): value is RunPageRequest {
  try { checkContractJson(value); } catch { return false; }
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const request = value as Record<string, unknown>;
  return Object.keys(request).length === 6 && Object.keys(request).every((key) => ['runId', 'version', 'sequence', 'collection', 'direction', 'page'].includes(key))
    && typeof request.runId === 'string' && /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(request.runId)
    && ['version', 'sequence', 'page'].every((key) => Number.isSafeInteger(request[key]) && (request[key] as number) >= (key === 'version' ? 1 : 0))
    && ['messages', 'inputs', 'tools', 'changes', 'validation', 'artifacts', 'currentValidation'].includes(request.collection as string)
    && ['first', 'next'].includes(request.direction as string) && (request.direction !== 'first' || request.page === 0);
}
function pageItems(snapshot: RunSnapshotView, collection: Exclude<RunCollection, 'artifacts' | 'currentValidation'>): Pick<RunPage, 'items'> & { cursor: string | null } {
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
  #renderer = new AbortController();
  #transport: PageConnection | undefined;
  #closed = false;
  constructor(private readonly ipc: Pick<IpcMain, 'handle' | 'removeHandler'>,
    private readonly validSender: (event: IpcMainInvokeEvent) => boolean,
    private readonly state: () => RunStoreState | undefined,
    private readonly artifactConnection: () => PageTransport | undefined = () => undefined,
    private readonly validationConnection: () => PageTransport | undefined = () => undefined) {
    ipc.handle(channel, (event, ...args: unknown[]) => this.read(event, args));
  }
  bind(transport: PageConnection): void {
    if (this.#closed || this.#transport) throw new Error('RUN_PAGE_BINDING_EXISTS');
    this.#transport = transport;
  }
  resetRenderer(): void {
    this.#renderer.abort();
    this.#positions.clear();
    if (!this.#closed) this.#renderer = new AbortController();
  }
  close(): void { this.#closed = true; this.resetRenderer(); this.#transport = undefined; this.ipc.removeHandler(channel); }
  private transport(): PageTransport | undefined { return typeof this.#transport === 'function' ? this.#transport() : this.#transport; }
  private matches(request: RunPageRequest): boolean {
    const state = this.state();
    return Boolean(state?.snapshot && !state.stale && state.selection.runId === request.runId
      && state.snapshot.run.id === request.runId && state.snapshot.run.version === request.version
      && state.snapshot.run.last_event_seq === request.sequence);
  }
  private async read(event: IpcMainInvokeEvent, args: unknown[]): Promise<RunPageResult> {
    if (!this.validSender(event) || args.length !== 1 || !valid(args[0])) return { ok: false, code: 'RUN_PAGE_INVALID' };
    const request = structuredClone(args[0]);
    const transport = this.transport();
    if (this.#closed || !transport) return { ok: false, code: 'RUN_PAGE_UNAVAILABLE' };
    const codec = transport.observationProtocol && transport.observationProtocol !== 'frozen-v2'
      ? new LogicalObservationCodec(transport.observationProtocol) : new FrozenV2BackendContractCodec();
    const connection = request.collection === 'artifacts' ? this.artifactConnection
      : request.collection === 'currentValidation' ? this.validationConnection : undefined;
    const independentTransport = connection?.();
    if (connection && !independentTransport) return { ok: false, code: 'RUN_PAGE_UNAVAILABLE' };
    if (!this.matches(request)) return { ok: false, code: 'RUN_PAGE_CHANGED' };
    if (this.#pending.size >= 2 || this.#pending.has(request.collection)) return { ok: false, code: 'RUN_PAGE_BUSY' };
    const snapshot = this.state()!.snapshot!;
    const selection = this.state()!.selection;
    const original = request.collection === 'artifacts' || request.collection === 'currentValidation'
      ? { items: [], cursor: null } : pageItems(snapshot, request.collection);
    const previous = this.#positions.get(request.collection);
    const same = previous?.runId === request.runId && previous.version === request.version && previous.sequence === request.sequence
      && previous.selection === selection;
    const position = same ? previous : { runId: request.runId, version: request.version, sequence: request.sequence, page: 0, cursor: original.cursor };
    if (connection && request.direction === 'next' && !same) return { ok: false, code: 'RUN_PAGE_CHANGED' };
    if (request.direction === 'next' && request.page !== position.page) return { ok: false, code: 'RUN_PAGE_CHANGED' };
    if (request.direction === 'next' && position.cursor === null) return { ok: false, code: 'RUN_PAGE_END' };
    const renderer = this.#renderer;
    const signal = AbortSignal.any([renderer.signal, AbortSignal.timeout(15_000)]);
    if (connection && request.direction === 'first') this.#positions.delete(request.collection);
    this.#pending.add(request.collection);
    try {
      let result = original;
      let applicability: Omit<CurrentValidationView, 'records' | 'next_cursor'> | undefined;
      let index = 0;
      if (request.direction === 'next' || connection) {
        index = request.direction === 'next' ? position.page + 1 : 0;
        if (!Number.isSafeInteger(index)) return { ok: false, code: 'RUN_PAGE_END' };
        const query = request.collection === 'tools' ? { tools_cursor: position.cursor! }
          : request.collection === 'changes' ? { changes_cursor: position.cursor! } : { validation_cursor: position.cursor! };
        const input: BackendRequest = request.collection === 'artifacts' || request.collection === 'currentValidation'
          ? { operation: request.collection === 'artifacts' ? 'listArtifacts' : 'getCurrentValidation', id: request.runId,
            query: { limit: 50, ...(request.direction === 'next' ? { cursor: position.cursor! } : {}) } }
          : request.collection === 'messages'
          ? { operation: 'listMessages', id: snapshot.run.session_id, query: { cursor: position.cursor!, limit: 50 } }
          : request.collection === 'inputs'
            ? { operation: 'listInputs', id: request.runId, query: { after_input_seq: Number(position.cursor), limit: 50 } }
            : { operation: 'getRun', id: request.runId, query: { ...query, limit: 50 } };
        const response = await (independentTransport ?? transport).request(input, { signal });
        codec.validateResponse(input.operation, response.status, response.body);
        let observed: RunSnapshotView;
        if (request.collection === 'messages' || request.collection === 'inputs' || request.collection === 'artifacts' || request.collection === 'currentValidation') {
          if (request.collection === 'currentValidation') {
            const current = response.body as CurrentValidationView;
            if (current.run_id !== request.runId || current.records.length > 50
              || new Set(current.records.map((record) => record.id)).size !== current.records.length) throw new Error('Invalid validation owner or page');
            const { records, next_cursor, ...metadata } = current;
            result = { items: records, cursor: next_cursor };
            applicability = metadata;
          } else if (request.collection === 'artifacts') {
            const artifacts = response.body as ArtifactPageView;
            if (artifacts.items.length > 50 || artifacts.items.some((item) => item.run_id !== request.runId)
              || new Set(artifacts.items.map((item) => item.id)).size !== artifacts.items.length) throw new Error('Invalid artifact owner');
            result = { items: artifacts.items, cursor: artifacts.next_cursor };
          } else if (request.collection === 'messages') {
            const messages = response.body as RunSnapshotView['messages'];
            if (messages.items.some((message) => message.session_id !== snapshot.run.session_id)) throw new Error('Invalid message owner');
            // Session pages can contain other Runs. Keep only this Run, but advance the original session cursor.
            result = { items: messages.items.filter((message) => message.run_id === request.runId), cursor: messages.next_cursor };
          } else {
            const inputs = response.body as InputPageView;
            this.validateInputRange(inputs, snapshot, Number(position.cursor));
            result = { items: inputs.items, cursor: inputs.next_after_input_seq === null ? null : String(inputs.next_after_input_seq) };
          }
          const check = await transport.request({ operation: 'getRun', id: request.runId }, { signal });
          codec.validateResponse('getRun', check.status, check.body);
          observed = check.body as RunSnapshotView;
          if (request.collection === 'messages' || request.collection === 'inputs') codec.validateResponse('getRun', 200, request.collection === 'messages'
              ? { ...observed, messages: { items: result.items, next_cursor: result.cursor } }
              : { ...observed, inputs: response.body });
        } else {
          observed = response.body as RunSnapshotView;
          result = pageItems(observed, request.collection);
        }
        if (observed.run.id !== snapshot.run.id || observed.run.session_id !== snapshot.run.session_id
          || observed.run.workspace_id !== snapshot.run.workspace_id || observed.run.version !== request.version
          || observed.run.last_event_seq !== request.sequence) return { ok: false, code: 'RUN_PAGE_CHANGED' };
        if (request.direction === 'next' && result.cursor !== null && result.cursor === position.cursor) throw new Error('Repeated cursor');
      }
      if (request.collection === 'inputs' && request.direction === 'first') this.validateInputRange(snapshot.inputs, snapshot, 0);
      if (signal.aborted || renderer !== this.#renderer || !this.validSender(event)) return { ok: false, code: 'RUN_PAGE_INTERRUPTED' };
      if (!this.matches(request) || this.state()?.selection !== selection || this.transport() !== transport) return { ok: false, code: 'RUN_PAGE_CHANGED' };
      if (connection && connection() !== independentTransport) return { ok: false, code: 'RUN_PAGE_UNAVAILABLE' };
      this.#positions.set(request.collection, { runId: request.runId, version: request.version, sequence: request.sequence, page: index, cursor: result.cursor, selection });
      return { ok: true, value: { runId: request.runId, version: request.version, sequence: request.sequence,
        collection: request.collection, page: index, hasMore: result.cursor !== null, items: structuredClone(result.items),
        ...(applicability ? { applicability: structuredClone(applicability) } : {}) } as RunPage };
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
