import { randomUUID } from 'node:crypto';
import type { MessageBoxOptions } from 'electron';
import type { RunSnapshotView } from '../../shared/runProjection.js';
import { FrozenV2BackendContractCodec } from './contractCodec.js';
import { LogicalObservationCodec } from './logicalObservationCodec.js';
import { checkContractJson } from './contractJson.js';
import { GenerationCodec, LogicalGenerationCodec, GenerationError, type ConfirmRequest, type GenerationStatus,
  type LogicalPrepareRequest, type LogicalPreparedGeneration,
  type PrepareRequest, type PreparedGeneration, type ProviderBinding, type ResolveRequest,
  type RevokeRequest } from './generationCodec.js';
import { GenerationHttpError } from './generationClient.js';
import { canonicalLifecycleJson, freezeLifecycle, type Readiness } from './lifecycleCodec.js';
import type { GenerationSelectionContext } from './generationSelection.js';
import type { GenerationCredentialSource } from '../../shared/generationCredentials.js';
import { generationCredentialSource, requireGenerationCredentialTarget } from './generationCredentials.js';

type PrepareDocument = PrepareRequest | LogicalPrepareRequest;
type PreparedDocument = PreparedGeneration | LogicalPreparedGeneration;

export interface GenerationPort<Request extends PrepareDocument = PrepareRequest, Prepared extends PreparedDocument = PreparedGeneration> {
  readonly instanceId: string;
  prepare(request: Request, signal?: AbortSignal): Promise<Prepared>;
  confirm(request: ConfirmRequest, signal?: AbortSignal): Promise<GenerationStatus>;
  resolve(request: ResolveRequest, signal?: AbortSignal): Promise<GenerationStatus>;
  revoke(request: RevokeRequest, signal?: AbortSignal): Promise<GenerationStatus>;
}

/** Supplied by main's document/selection owner, never by a confirmation IPC body. */
export interface NativeGenerationContext extends GenerationSelectionContext {
  /** Optional independent main observation; otherwise only the original prepare summary owns this identity. */
  readonly rootIdentity?: string;
}

/** Trusted configuration maps the entire target to an explicit credential source. */
export type GenerationCredentialBinding = { readonly provider: ProviderBinding } &
  ({ readonly credentialEnv: string } | { readonly credential: GenerationCredentialSource });
interface BoundCredential { readonly provider: ProviderBinding; readonly credential: GenerationCredentialSource }

export interface NativeGenerationOptions {
  readonly credentialBindings: readonly GenerationCredentialBinding[];
  readonly context: () => NativeGenerationContext | null;
  readonly readiness: (signal: AbortSignal) => Promise<Readiness>;
  readonly observeRun: (runId: string, signal: AbortSignal) => Promise<RunSnapshotView>;
  readonly showMessageBox?: (options: MessageBoxOptions) => Promise<{ response: number }>;
  readonly readCredential?: (environmentName: string) => string | undefined | Promise<string | undefined>;
  readonly resolveCredential?: (source: GenerationCredentialSource, provider: ProviderBinding) => Promise<string | undefined>;
  readonly beforeCredential?: (handle: string, confirmationId: string) => Promise<void>;
  readonly now?: () => number;
}

interface Entry<Request extends PrepareDocument, Prepared extends PreparedDocument> {
  readonly handle: string;
  readonly request: Request;
  readonly context: NativeGenerationContext;
  prepared?: Prepared;
  busy: boolean;
  attempted: boolean;
  confirmationId?: string;
  revokeRequest?: RevokeRequest;
}

export interface PreparedNativeGeneration<Prepared extends PreparedDocument = PreparedGeneration> { readonly handle: string; readonly summary: Prepared }
export type NativeGenerationResult = { readonly outcome: 'observed'; readonly status: GenerationStatus }
  | { readonly outcome: 'cancelled' }
  | { readonly outcome: 'not_sent'; readonly code: 'GENERATION_CONFIRMATION_NOT_SENT' }
  | { readonly outcome: 'unknown'; readonly code: 'GENERATION_RESOLVE_REQUIRED' };

function fail(code: string): never { throw new GenerationError(code); }
function same(left: unknown, right: unknown): boolean { return canonicalLifecycleJson(left) === canonicalLifecycleJson(right); }
function display(value: string): string {
  // Literal escaping prevents newlines/bidi controls in names and paths from changing native labels.
  return JSON.stringify(value).replace(/[\u007f-\u009f\u2028\u2029\u202a-\u202e\u2066-\u2069]/g,
    (character) => `\\u${character.charCodeAt(0).toString(16).padStart(4, '0')}`);
}

function detailLines(label: string, value: string): string[] {
  const lines: string[] = [];
  let line = `${label}: `;
  let width = line.length;
  // Count wide/unknown glyphs conservatively; never split a Unicode code point.
  for (const character of value) {
    const size = /^[\x20-\x7e]$/.test(character) && !/[MWmw@#%&]/.test(character) ? 1 : 2;
    if (width + size > 48) {
      lines.push(line);
      line = '  ';
      width = 2;
    }
    line += character;
    width += size;
  }
  return [...lines, line];
}

/** Only immutable backend facts and the trusted env mapping enter the native prompt. */
export function generationConfirmationOptions(summary: PreparedGeneration, credentialEnv: string): MessageBoxOptions {
  const budget = summary.request.budget;
  const detail = [
    ...detailLines('Workspace', display(summary.canonical_root)),
    ...detailLines('Workspace ID', summary.workspace_id),
    ...detailLines('Session', summary.session_id),
    ...detailLines('Root identity', display(summary.root_identity)),
    ...detailLines('Provider', `${summary.provider_binding.provider_id} / ${summary.provider_binding.api_profile}`),
    ...detailLines('Endpoint', display(summary.provider_binding.endpoint)),
    ...detailLines('Model', display(summary.model_profile.model_id)),
    ...detailLines('Configuration', `${display(summary.provider_binding.config_id)} @ ${summary.provider_binding.config_version}`),
    ...detailLines('Credential', `${display(summary.provider_binding.credential_ref)} -> ${credentialEnv}`),
    ...detailLines('Profile', `${summary.profile_id} @ ${summary.profile_version}`),
    ...detailLines('Profile SHA256', summary.profile_sha256),
    ...detailLines('Adapter', summary.model_profile.adapter_version),
    ...detailLines('Mode', `${summary.execution_mode}; permissions: ${summary.permission_preset}`),
    ...detailLines('Thinking', `${summary.thinking}; streaming: ${summary.streaming}`),
    ...detailLines('Capabilities', summary.capabilities.join(', ')),
    ...detailLines('Catalog', `${summary.tool_catalog.catalog_id} @ ${summary.tool_catalog.version}`),
    ...detailLines('Catalog SHA256', summary.tool_catalog.catalog_digest),
    ...detailLines('Model attempts', String(budget.max_model_attempts)),
    ...detailLines('Attempts per step', String(budget.max_attempts_per_step)),
    ...detailLines('Total tokens', String(budget.max_total_tokens)),
    ...detailLines('Output tokens per attempt', String(budget.max_output_tokens_per_attempt)),
    ...detailLines('Active seconds', String(budget.max_active_seconds)),
    ...detailLines('Deadline seconds', String(budget.deadline_seconds)),
    ...detailLines('Graph steps', String(budget.max_graph_steps)),
    ...detailLines('Request', display(summary.request.text)),
    ...summary.sources.flatMap((source) => detailLines('Source', `${source.id} @ ${source.version} SHA256 ${source.content_hash}`)),
    ...detailLines('Scope', summary.intent.confirmation_scope),
    ...detailLines('Intent', summary.intent.intent_id),
    ...detailLines('Intent SHA256', summary.intent.sha256),
    ...detailLines('Expires', summary.expires_at),
  ];
  // Bound native content height as well as width. Keep every field or refuse.
  if (detail.length > 42) fail('GENERATION_CONFIRMATION_TOO_LARGE');
  return { type: 'question', title: 'Confirm Run', message: 'Authorize this Run?', detail: detail.join('\n'),
    buttons: ['Cancel', 'Authorize Run'], defaultId: 0, cancelId: 0, noLink: true };
}

/** Main-only retained intents. This module does not install IPC or enable production generation. */
class RetainedGenerationBroker<Request extends PrepareDocument, Prepared extends PreparedDocument> {
  readonly #codec: GenerationCodec | LogicalGenerationCodec;
  readonly #runCodec: FrozenV2BackendContractCodec | LogicalObservationCodec;
  readonly #confirmationOptions: ((summary: Prepared, credential: string) => MessageBoxOptions) | undefined;
  readonly #client: GenerationPort<Request, Prepared>;
  readonly #options: NativeGenerationOptions;
  readonly #bindings: readonly BoundCredential[];
  readonly #entries = new Map<string, Entry<Request, Prepared>>();
  readonly #keys = new Map<string, Entry<Request, Prepared>>();
  readonly #active = new Set<AbortController>();
  #closed = false;
  #revision = 0;
  #promptOpen = false;

  constructor(client: GenerationPort<Request, Prepared>, options: NativeGenerationOptions,
    codec: GenerationCodec | LogicalGenerationCodec, runCodec: FrozenV2BackendContractCodec | LogicalObservationCodec,
    confirmationOptions?: (summary: Prepared, credential: string) => MessageBoxOptions) {
    this.#codec = codec;
    this.#runCodec = runCodec;
    this.#confirmationOptions = confirmationOptions;
    checkContractJson(options.credentialBindings);
    if (!Array.isArray(options.credentialBindings) || options.credentialBindings.length > 64) fail('GENERATION_CONFIG_INVALID');
    const bindings = structuredClone(options.credentialBindings).map((binding) => {
      if (Object.keys(binding).length !== 2 || !Object.hasOwn(binding, 'provider')
        || (!Object.hasOwn(binding, 'credentialEnv') && !Object.hasOwn(binding, 'credential'))) fail('GENERATION_CONFIG_INVALID');
      const credential = generationCredentialSource('credential' in binding ? binding.credential : binding.credentialEnv);
      requireGenerationCredentialTarget(credential, binding.provider);
      return { provider: binding.provider, credential };
    });
    if (new Set(bindings.map((binding) => canonicalLifecycleJson(binding.provider))).size !== bindings.length) fail('GENERATION_CONFIG_INVALID');
    this.#bindings = freezeLifecycle(bindings);
    this.#client = client;
    this.#options = { ...options };
  }

  async prepare(input: Request): Promise<PreparedNativeGeneration<Prepared>> {
    this.open();
    this.#codec.validate('PrepareRequest', input);
    const request = freezeLifecycle(structuredClone(input));
    const context = this.context();
    if (request.instance_id !== this.#client.instanceId || request.session_id !== context.sessionId
      || request.confirmation_scope !== context.confirmationScope) fail('GENERATION_SELECTION_CHANGED');
    const key = `${request.session_id}\0${request.idempotency_key}`;
    let entry = this.#keys.get(key);
    if (entry && (!same(entry.request, request) || !same(entry.context, context))) fail('GENERATION_REQUEST_CHANGED');
    if (!entry) {
      if (this.#entries.size >= 64) fail('GENERATION_CAPACITY');
      entry = { handle: randomUUID(), request, context, busy: false, attempted: false };
      this.#entries.set(entry.handle, entry);
      this.#keys.set(key, entry);
    }
    const original = entry;
    return this.operation(original, async (signal) => {
      const revision = this.#revision;
      await this.ready(signal);
      this.current(original);
      const prepared = await this.#client.prepare(original.request, signal);
      this.#codec.validate('PreparedGeneration', prepared);
      this.current(original);
      if (signal.aborted || revision !== this.#revision) fail('GENERATION_SELECTION_CHANGED');
      if (prepared.instance_id !== this.#client.instanceId || prepared.session_id !== request.session_id
        || prepared.idempotency_key !== request.idempotency_key || prepared.intent.confirmation_scope !== request.confirmation_scope
        || !same(prepared.request, request.request) || prepared.workspace_id !== context.workspaceId
        || prepared.canonical_root !== context.canonicalRoot
        || (context.rootIdentity !== undefined && prepared.root_identity !== context.rootIdentity)) fail('GENERATION_EVIDENCE_MISMATCH');
      this.binding(prepared);
      if (original.prepared) {
        const { status: _oldStatus, ...oldSummary } = original.prepared;
        const { status: _newStatus, ...newSummary } = prepared;
        if (!same(oldSummary, newSummary)) fail('GENERATION_EVIDENCE_MISMATCH');
      }
      original.prepared = freezeLifecycle(structuredClone(prepared));
      return freezeLifecycle({ handle: original.handle, summary: original.prepared });
    });
  }

  async confirm(handle: string): Promise<NativeGenerationResult> {
    if (!this.#options.showMessageBox || !this.#confirmationOptions) fail('GENERATION_SEND_REQUIRED');
    return this.dispatch(handle, true);
  }

  /** A main-owned Send action uses the original prepared intent without a second prompt. */
  start(handle: string): Promise<NativeGenerationResult> {
    return this.dispatch(handle, false);
  }

  private async dispatch(handle: string, prompt: boolean): Promise<NativeGenerationResult> {
    const entry = this.entry(handle);
    if (entry.attempted) fail('GENERATION_RESOLVE_ONLY');
    if (this.#promptOpen) fail('GENERATION_CONFIRMATION_PENDING');
    this.#promptOpen = true;
    try {
      return await this.operation(entry, async (signal) => {
        const prepared = entry.prepared!;
        const revision = this.#revision;
        this.current(entry);
        const status = this.status(entry, await this.#client.resolve(this.reference(entry), signal));
        if (!status.confirmable || status.confirmation_id !== null || status.worker_state !== 'not_received'
          || status.state !== 'prepared' || status.expired) fail('GENERATION_NOT_CONFIRMABLE');
        this.current(entry);
        this.unexpired(prepared);
        const binding = this.binding(prepared);
        if (prompt) {
          const label = binding.credential.kind === 'environment' ? binding.credential.name : `API Key ${binding.credential.reference}`;
          const response = await this.#options.showMessageBox!(this.#confirmationOptions!(prepared, label));
          if (response.response !== 1) return { outcome: 'cancelled' };
        }
        this.current(entry);
        if (revision !== this.#revision || signal.aborted) fail('GENERATION_SELECTION_CHANGED');
        await this.ready(signal);
        this.current(entry);
        if (revision !== this.#revision) fail('GENERATION_SELECTION_CHANGED');
        this.unexpired(prepared);
        entry.confirmationId = randomUUID();
        // This is deliberately before credential access. No failure can make this handle upload twice.
        entry.attempted = true;
        let secret: string | undefined;
        let dispatched = false;
        try {
          await this.#options.beforeCredential?.(entry.handle, entry.confirmationId);
          await this.ready(signal);
          this.current(entry);
          if (revision !== this.#revision || signal.aborted) fail('GENERATION_SELECTION_CHANGED');
          this.unexpired(prepared);
          if (this.#options.resolveCredential) secret = await this.#options.resolveCredential(binding.credential, binding.provider);
          else if (binding.credential.kind === 'environment') {
            secret = await (this.#options.readCredential ?? ((name: string) => process.env[name]))(binding.credential.name);
          } else fail('GENERATION_CREDENTIAL_UNAVAILABLE');
          if (typeof secret !== 'string' || !/^[!-~]{1,4096}$/.test(secret)) fail('GENERATION_CREDENTIAL_UNAVAILABLE');
          this.current(entry);
          if (revision !== this.#revision || signal.aborted) fail('GENERATION_SELECTION_CHANGED');
          await this.ready(signal);
          this.current(entry);
          if (revision !== this.#revision || signal.aborted) fail('GENERATION_SELECTION_CHANGED');
          this.unexpired(prepared);
          const request: ConfirmRequest = { ...this.reference(entry), confirmation_id: entry.confirmationId, secret };
          this.#codec.validate('ConfirmRequest', request);
          dispatched = true;
          const result = this.status(entry, await this.#client.confirm(request, signal));
          return { outcome: 'observed', status: result };
        } catch {
          return dispatched ? { outcome: 'unknown', code: 'GENERATION_RESOLVE_REQUIRED' }
            : { outcome: 'not_sent', code: 'GENERATION_CONFIRMATION_NOT_SENT' };
        } finally { secret = undefined; }
      });
    } finally { this.#promptOpen = false; }
  }

  async resolve(handle: string): Promise<GenerationStatus> {
    const entry = this.entry(handle);
    return this.operation(entry, async (signal) => this.status(entry, await this.#client.resolve(this.reference(entry), signal)));
  }

  /** A repeated explicit revoke preserves its original key and version after reply loss. */
  async revoke(handle: string, idempotencyKey: string): Promise<GenerationStatus> {
    const entry = this.entry(handle);
    return this.operation(entry, async (signal) => {
      if (entry.revokeRequest && entry.revokeRequest.idempotency_key !== idempotencyKey) fail('GENERATION_REQUEST_CHANGED');
      if (!entry.revokeRequest) {
        const status = this.status(entry, await this.#client.resolve(this.reference(entry), signal));
        let version: number | null = null;
        if (status.state === 'consumed') {
          const snapshot = await this.#options.observeRun(status.run!.id, signal);
          const codec = this.#runCodec instanceof LogicalObservationCodec
            ? new LogicalObservationCodec(snapshot.contract_version === 'logical-observation.v2' ? 'logical-observation.v2' : 'logical-observation.v1')
            : this.#runCodec;
          codec.validateResponse('getRun', 200, snapshot);
          const run = snapshot.run;
          if (run.id !== status.run!.id || run.session_id !== entry.context.sessionId
            || run.workspace_id !== entry.context.workspaceId) fail('GENERATION_EVIDENCE_MISMATCH');
          version = run.version;
        }
        const request: RevokeRequest = { ...this.reference(entry), expected_run_version: version, idempotency_key: idempotencyKey };
        this.#codec.validate('RevokeRequest', request);
        entry.revokeRequest = freezeLifecycle(request);
      }
      try { return this.status(entry, await this.#client.revoke(entry.revokeRequest, signal)); }
      catch (error) {
        // Only a validated, explicit version refusal permits a new version on the next user action.
        if (error instanceof GenerationHttpError && error.status === 409
          && ['RUN_VERSION_CONFLICT', 'RUN_VERSION_REQUIRED'].includes(error.code)) entry.revokeRequest = undefined;
        throw error;
      }
    });
  }

  /** Navigation/configuration changes invalidate open prompts; original receipts remain resolvable. */
  invalidate(): void {
    this.#revision += 1;
    for (const controller of this.#active) controller.abort();
  }

  close(): void { this.#closed = true; this.invalidate(); }

  private open(): void { if (this.#closed) fail('GENERATION_CLOSED'); }
  private entry(handle: string): Entry<Request, Prepared> {
    this.open();
    const entry = typeof handle === 'string' ? this.#entries.get(handle) : undefined;
    if (!entry?.prepared) fail('GENERATION_HANDLE_INVALID');
    return entry;
  }
  private context(): NativeGenerationContext {
    const context = this.#options.context();
    try {
      checkContractJson(context);
      const fields = ['workspaceId', 'sessionId', 'canonicalRoot', 'confirmationScope'] as const;
      if (!context || Object.keys(context).some((key) => ![...fields, 'rootIdentity'].includes(key))
        || fields.some((key) => typeof context[key] !== 'string' || !context[key])
        || (Object.hasOwn(context, 'rootIdentity') && (typeof context.rootIdentity !== 'string' || !context.rootIdentity))) throw new Error();
      return freezeLifecycle(structuredClone(context));
    } catch { return fail('GENERATION_SELECTION_CHANGED'); }
  }
  private current(entry: Entry<Request, Prepared>): void {
    this.open();
    if (!same(this.context(), entry.context)) fail('GENERATION_SELECTION_CHANGED');
  }
  private binding(summary: Prepared): BoundCredential {
    const binding = this.#bindings.find((candidate) => same(candidate.provider, summary.provider_binding));
    if (!binding) fail('GENERATION_CONFIG_UNTRUSTED');
    return binding;
  }
  private reference(entry: Entry<Request, Prepared>): ResolveRequest {
    return { instance_id: this.#client.instanceId, intent: entry.prepared!.intent };
  }
  private status(entry: Entry<Request, Prepared>, value: GenerationStatus): GenerationStatus {
    this.#codec.validate('GenerationStatus', value);
    if (value.instance_id !== this.#client.instanceId || !same(value.intent, entry.prepared!.intent)
      || (entry.confirmationId !== undefined && value.confirmation_id !== null && value.confirmation_id !== entry.confirmationId)
      || (value.run !== null && (value.run.session_id !== entry.context.sessionId || value.run.workspace_id !== entry.context.workspaceId))) fail('GENERATION_EVIDENCE_MISMATCH');
    return freezeLifecycle(structuredClone(value));
  }
  private unexpired(summary: Prepared): void {
    const now = (this.#options.now ?? Date.now)();
    if (!Number.isFinite(now) || now < Date.parse(summary.created_at) || now >= Date.parse(summary.expires_at)) fail('GENERATION_INTENT_EXPIRED');
  }
  private async ready(signal: AbortSignal): Promise<void> {
    const state = await this.#options.readiness(signal);
    this.open();
    if (signal.aborted || state.instance_id !== this.#client.instanceId || !state.compatible
      || state.health !== 'healthy' || state.phase !== 'ready' || !state.admission_open) fail('GENERATION_NOT_READY');
  }
  private async operation<T>(entry: Entry<Request, Prepared>, work: (signal: AbortSignal) => Promise<T>): Promise<T> {
    this.open();
    if (entry.busy) fail('GENERATION_BUSY');
    const controller = new AbortController();
    entry.busy = true;
    this.#active.add(controller);
    try { return await work(controller.signal); }
    finally { entry.busy = false; this.#active.delete(controller); }
  }
}

export class NativeGenerationBroker extends RetainedGenerationBroker<PrepareRequest, PreparedGeneration> {
  constructor(client: GenerationPort, options: NativeGenerationOptions) {
    super(client, options, new GenerationCodec(), new FrozenV2BackendContractCodec(), generationConfirmationOptions);
  }
}

/** Explicit logical Send composition. No modal, legacy budget conversion or inferred protocol. */
export class LogicalGenerationBroker extends RetainedGenerationBroker<LogicalPrepareRequest, LogicalPreparedGeneration> {
  constructor(client: GenerationPort<LogicalPrepareRequest, LogicalPreparedGeneration>, options: Omit<NativeGenerationOptions, 'showMessageBox'>) {
    super(client, options, new LogicalGenerationCodec(), new LogicalObservationCodec());
  }
}
