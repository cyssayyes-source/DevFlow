import { randomUUID } from 'node:crypto';
import type { GenerationCredentialSource } from '../../shared/generationCredentials.js';
import { generationCredentialSource, requireGenerationCredentialTarget } from './generationCredentials.js';
import { NativeGenerationBroker, LogicalGenerationBroker, type GenerationPort, type NativeGenerationOptions,
  type PreparedNativeGeneration, type NativeGenerationResult } from './generationBroker.js';
import { GenerationCodec, LogicalGenerationCodec, GenerationError, type GenerationStatus, type PrepareRequest, type PreparedGeneration,
  type LogicalPrepareRequest, type LogicalPreparedGeneration,
  type ResolveRequest } from './generationCodec.js';
import { ProfilesCodec, LogicalProfilesCodec, CombinedProfilesCodec, CompactionProfilesCodec, type ProfileRecord, type RegisterRequest, type RevokeRequest } from './profilesCodec.js';
import { DesktopProfilesHttpError } from './profileClient.js';
import type { DesktopProfilesClient, LogicalDesktopProfileClient, CombinedDesktopProfileClient, CompactionDesktopProfileClient } from './profileClient.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';
import { validateProfileJournal, type GenerationProfileJournalPort, type ProfileJournalEntry,
  type ProfileMutation, type ProfileMutationOutcome } from './generationProfileJournal.js';
export type { ProfileMutationOutcome } from './generationProfileJournal.js';

type ProfilesPort = Pick<DesktopProfilesClient, 'instanceId' | 'register' | 'resolveRegister' | 'revoke' | 'resolveRevoke' | 'get'>;
type LogicalProfilesPort = Pick<LogicalDesktopProfileClient, keyof ProfilesPort>;
type CompactionProfilesPort = Pick<CompactionDesktopProfileClient, keyof ProfilesPort>;
type CombinedProfilesPort = Pick<CombinedDesktopProfileClient, keyof ProfilesPort>;
export type NativeDesktopAgentOptions = Omit<NativeGenerationOptions, 'credentialBindings'> & {
  readonly profileJournal?: GenerationProfileJournalPort;
};
export type LogicalDesktopAgentOptions = Omit<NativeDesktopAgentOptions, 'showMessageBox'>;
type Mutation = ProfileMutation;
type RequestDocument = PrepareRequest | LogicalPrepareRequest;
type PreparedDocument = PreparedGeneration | LogicalPreparedGeneration;
type AgentBroker<Request extends RequestDocument, Prepared extends PreparedDocument> = Pick<NativeGenerationBroker,
  'start' | 'confirm' | 'revoke' | 'invalidate' | 'close'> & {
  prepare(request: Request): Promise<PreparedNativeGeneration<Prepared>>;
};
interface MutationEntry { readonly handle: string; readonly mutation: Mutation; busy: boolean; result?: ProfileMutationOutcome }
interface Selection<Request extends RequestDocument, Prepared extends PreparedDocument> {
  readonly record: ProfileRecord; readonly credential: GenerationCredentialSource; readonly broker: AgentBroker<Request, Prepared>;
}
interface IntentEntry<Request extends RequestDocument, Prepared extends PreparedDocument> {
  readonly broker: AgentBroker<Request, Prepared>; readonly configId: string; readonly original: PreparedNativeGeneration<Prepared>;
  readonly reference: ResolveRequest;
  confirmationId?: string;
}
const same = (left: unknown, right: unknown): boolean => canonicalLifecycleJson(left) === canonicalLifecycleJson(right);
function fail(code: string): never { throw new GenerationError(code); }

/** Main-only composition. Only registered exact profile/credential metadata supplies a binding. */
class RetainedDesktopAgent<Request extends RequestDocument, Prepared extends PreparedDocument> {
  readonly #codec: ProfilesCodec | LogicalProfilesCodec | CombinedProfilesCodec | CompactionProfilesCodec;
  readonly #generationCodec: GenerationCodec | LogicalGenerationCodec;
  readonly #selections = new Map<string, Selection<Request, Prepared>>();
  readonly #mutations = new Map<string, MutationEntry>();
  readonly #intents = new Map<string, IntentEntry<Request, Prepared>>();
  readonly #revisions = new Map<string, number>();
  #revision = 0;
  #closed = false;
  #restore: Promise<void> | undefined;
  #journalFault = false;

  constructor(private readonly profiles: ProfilesPort, private readonly generation: GenerationPort<Request, Prepared>,
    private readonly options: NativeDesktopAgentOptions, private readonly mode: 'budget.v1' | 'loop_only.v1',
    private readonly createBroker: (port: GenerationPort<Request, Prepared>, options: NativeGenerationOptions) => AgentBroker<Request, Prepared>,
    combined: boolean | 'desktop-profiles.v4' = false) {
    if ((typeof combined !== 'boolean' && combined !== 'desktop-profiles.v4') || (combined && mode !== 'loop_only.v1')) fail('PROFILE_PROTOCOL_INCOMPATIBLE');
    this.#codec = combined === 'desktop-profiles.v4' ? new CompactionProfilesCodec()
      : combined ? new CombinedProfilesCodec() : mode === 'loop_only.v1' ? new LogicalProfilesCodec() : new ProfilesCodec();
    this.#generationCodec = mode === 'loop_only.v1' ? new LogicalGenerationCodec() : new GenerationCodec();
    if (profiles.instanceId !== generation.instanceId) fail('GENERATION_INSTANCE_CHANGED');
  }

  /** No secret is read by configuration registration, selection or receipt resolution. */
  async register(request: RegisterRequest, credentialSource: string | GenerationCredentialSource): Promise<ProfileMutationOutcome> {
    await this.restoreProfiles();
    this.storageHealthy();
    this.#codec.validate('RegisterRequest', request);
    const credential = generationCredentialSource(credentialSource);
    requireGenerationCredentialTarget(credential, { endpoint: request.proposal.endpoint,
      api_profile: request.proposal.provider_id === 'openai' ? 'openai.responses.v1' : 'deepseek.chat-completions.v1',
      purpose: 'generation', trusted_local_development: false });
    return this.mutate({ operation: 'register', request: structuredClone(request), credential });
  }

  async revokeProfile(request: RevokeRequest): Promise<ProfileMutationOutcome> {
    await this.restoreProfiles();
    this.storageHealthy();
    this.#codec.validate('RevokeRequest', request);
    return this.mutate({ operation: 'revoke', request: structuredClone(request) });
  }

  /** Lost mutation replies are queried with their original key/body, never automatically resent. */
  async resolveMutation(handle: string): Promise<ProfileMutationOutcome> {
    await this.restoreProfiles();
    this.storageHealthy();
    this.open();
    const entry = this.#mutations.get(handle);
    if (!entry) fail('GENERATION_HANDLE_INVALID');
    if (entry.busy) fail('GENERATION_BUSY');
    if (entry.result?.outcome === 'observed' || entry.result?.outcome === 'rejected') return entry.result;
    return this.dispatchMutation(entry, true);
  }

  /** Reopening requires main's original full record and credential mapping plus a fresh exact backend observation. */
  async selectProfile(record: ProfileRecord, credentialSource: string | GenerationCredentialSource): Promise<void> {
    const document = this.#revision;
    await this.restoreProfiles();
    this.storageHealthy();
    this.open();
    if (this.#revision !== document) fail('GENERATION_CONFIG_UNTRUSTED');
    this.#codec.validate('ProfileRecord', record);
    if (!this.modeMatches(record)) fail('GENERATION_CONFIG_UNTRUSTED');
    const credential = generationCredentialSource(credentialSource);
    requireGenerationCredentialTarget(credential, record.provider_binding);
    const original = freezeLifecycle(structuredClone(record));
    const configId = original.proposal.config_id;
    if (this.pending(configId)) fail('GENERATION_PROFILE_OUTCOME_PENDING');
    this.retire(configId);
    const revision = this.#revisions.get(configId);
    const response = await this.profiles.get({ instance_id: this.profiles.instanceId, config_id: configId, version: null });
    this.open();
    this.#codec.validate('RecordResult', response);
    if (this.#revisions.get(configId) !== revision || this.#revision !== document || this.pending(configId)
      || response.instance_id !== this.profiles.instanceId || response.selection_mode !== 'current_on_prepare'
      || !same(response.record, original) || original.status !== 'current') fail('GENERATION_CONFIG_UNTRUSTED');
    this.bind(original, credential);
  }

  async prepare(configId: string, request: Request): Promise<PreparedNativeGeneration<Prepared>> {
    const document = this.#revision;
    await this.restoreProfiles();
    this.storageHealthy();
    this.open();
    if (this.#revision !== document) fail('GENERATION_CONFIG_UNTRUSTED');
    if (!this.#selections.has(configId) && !this.pending(configId)) {
      const retained = [...this.#mutations.values()].filter((entry) => this.config(entry.mutation) === configId).at(-1);
      if (retained?.mutation.operation === 'register' && retained.result?.outcome === 'observed'
        && retained.result.result.record?.status === 'current' && this.modeMatches(retained.result.result.record)) {
        await this.selectProfile(retained.result.result.record, retained.mutation.credential);
      }
    }
    const selection = this.#selections.get(configId);
    if (!selection || this.pending(configId)) fail('GENERATION_CONFIG_UNTRUSTED');
    if (request.request.model.configuration_ref !== configId) fail('GENERATION_CONFIG_UNTRUSTED');
    if (this.#intents.size >= 256) fail('GENERATION_CAPACITY');
    const prepared = await selection.broker.prepare(request);
    this.open();
    if (this.#selections.get(configId) !== selection) fail('GENERATION_CONFIG_UNTRUSTED');
    if (!this.#intents.has(prepared.handle)) {
      this.#intents.set(prepared.handle, { broker: selection.broker, configId, original: prepared,
        reference: freezeLifecycle({ instance_id: this.generation.instanceId, intent: prepared.summary.intent }) });
    }
    return prepared;
  }

  confirm(handle: string): Promise<NativeGenerationResult> {
    this.storageHealthy();
    const entry = this.intent(handle);
    if (this.#selections.get(entry.configId)?.broker !== entry.broker || this.pending(entry.configId)) fail('GENERATION_CONFIG_UNTRUSTED');
    return entry.broker.confirm(handle);
  }

  start(handle: string): Promise<NativeGenerationResult> {
    this.storageHealthy();
    const entry = this.intent(handle);
    if (this.#selections.get(entry.configId)?.broker !== entry.broker || this.pending(entry.configId)) fail('GENERATION_CONFIG_UNTRUSTED');
    return entry.broker.start(handle);
  }

  /** Original references survive closing a broker after configuration replacement or revocation. */
  async resolve(handle: string): Promise<GenerationStatus> {
    const entry = this.intent(handle);
    const status = await this.generation.resolve(entry.reference);
    this.open();
    this.#generationCodec.validate('GenerationStatus', status);
    if (!same(status.intent, entry.reference.intent) || status.instance_id !== this.generation.instanceId
      || (entry.confirmationId !== undefined && status.confirmation_id !== null && status.confirmation_id !== entry.confirmationId)
      || (status.run && (status.run.workspace_id !== entry.original.summary.workspace_id
        || status.run.session_id !== entry.original.summary.session_id))) fail('GENERATION_EVIDENCE_MISMATCH');
    return status;
  }

  revokeRun(handle: string, idempotencyKey: string): Promise<GenerationStatus> {
    const entry = this.intent(handle);
    return entry.broker.revoke(handle, idempotencyKey);
  }

  invalidate(): void {
    this.#revision += 1;
    for (const selection of this.#selections.values()) selection.broker.invalidate();
  }
  close(): void {
    this.#closed = true;
    for (const selection of this.#selections.values()) selection.broker.close();
    this.#selections.clear();
  }

  /** Load only non-secret facts. An interrupted mutation becomes resolve-only after restart. */
  async restoreProfiles(): Promise<readonly ProfileJournalEntry[]> {
    this.open();
    this.#restore ??= (async () => {
      try {
        const entries = this.options.profileJournal ? validateProfileJournal(await this.options.profileJournal.load()) : [];
        this.open();
        for (const entry of entries) {
          this.#mutations.set(entry.handle, { handle: entry.handle, mutation: entry.mutation, busy: false,
            result: entry.result ?? freezeLifecycle({ handle: entry.handle, outcome: 'unknown', code: 'GENERATION_PROFILE_RESOLVE_REQUIRED' }) });
        }
      } catch (error) {
        if (error instanceof GenerationError && error.code === 'GENERATION_CLOSED') throw error;
        this.#journalFault = true;
        fail('GENERATION_PROFILE_STORAGE_FAILED');
      }
    })();
    await this.#restore;
    this.open();
    this.storageHealthy();
    return this.profileHistory();
  }

  /** Retain original handles for diagnostics even when a local persistence failure blocks writes. */
  profileHistory(): readonly ProfileJournalEntry[] {
    return freezeLifecycle([...this.#mutations.values()].map(({ handle, mutation, result }) => ({ handle, mutation, result: result ?? null })));
  }

  private storageHealthy(): void { if (this.#journalFault) fail('GENERATION_PROFILE_STORAGE_FAILED'); }
  private async persistProfiles(): Promise<void> {
    if (!this.options.profileJournal) return;
    try {
      await this.options.profileJournal.save([...this.#mutations.values()]
        .map(({ handle, mutation, result }) => ({ handle, mutation, result: result ?? null })));
    } catch {
      this.#journalFault = true;
      this.invalidate();
      fail('GENERATION_PROFILE_STORAGE_FAILED');
    }
  }

  private open(): void { if (this.#closed) fail('GENERATION_CLOSED'); }
  private intent(handle: string): IntentEntry<Request, Prepared> {
    this.open();
    const entry = typeof handle === 'string' ? this.#intents.get(handle) : undefined;
    if (!entry) fail('GENERATION_HANDLE_INVALID');
    return entry;
  }
  private pending(configId: string): boolean {
    return [...this.#mutations.values()].some((entry) => this.config(entry.mutation) === configId
      && (entry.busy || entry.result?.outcome === 'unknown'));
  }
  private config(mutation: Mutation): string {
    return mutation.operation === 'register' ? mutation.request.proposal.config_id : mutation.request.config_id;
  }
  private retire(configId: string): void {
    if (!this.#revisions.has(configId) && this.#revisions.size >= 256) fail('GENERATION_CAPACITY');
    this.#revisions.set(configId, (this.#revisions.get(configId) ?? 0) + 1);
    this.#selections.get(configId)?.broker.close();
    this.#selections.delete(configId);
  }
  private modeMatches(record: ProfileRecord): boolean {
    if ((this.#codec instanceof CompactionProfilesCodec) !== ('compaction_policy' in record)) return false;
    return this.mode === 'loop_only.v1'
      ? 'limits_mode' in record && record.limits_mode === 'loop_only.v1'
      : !('limits_mode' in record);
  }
  private bind(record: ProfileRecord, credential: GenerationCredentialSource): void {
    if (!this.modeMatches(record)) fail('GENERATION_CONFIG_UNTRUSTED');
    this.retire(record.proposal.config_id);
    const original = freezeLifecycle(structuredClone(record));
    const broker = this.createBroker({
      instanceId: this.generation.instanceId,
      prepare: async (request, signal) => {
        const summary = await this.generation.prepare(request, signal);
        this.matches(original, summary);
        return summary;
      },
      confirm: (request, signal) => {
        const entry = [...this.#intents.values()].find((item) => same(item.reference.intent, request.intent));
        if (!entry) fail('GENERATION_HANDLE_INVALID');
        entry.confirmationId = request.confirmation_id;
        return this.generation.confirm(request, signal);
      },
      resolve: (request, signal) => this.generation.resolve(request, signal),
      revoke: (request, signal) => this.generation.revoke(request, signal),
    }, { ...this.options, credentialBindings: [{ provider: original.provider_binding, credential }] });
    this.#selections.set(record.proposal.config_id, { record: original, credential, broker });
  }
  private matches(record: ProfileRecord, summary: Prepared): void {
    if (!['provider_binding', 'model_profile', 'tool_catalog', 'capabilities', 'profile_id', 'profile_version', 'profile_sha256']
      .every((key) => same(record[key as keyof ProfileRecord], summary[key as keyof PreparedGeneration]))
      || summary.thinking !== record.proposal.thinking || summary.streaming !== record.proposal.streaming) fail('GENERATION_CONFIG_UNTRUSTED');
  }
  private async mutate(mutation: Mutation): Promise<ProfileMutationOutcome> {
    this.open();
    if (mutation.request.instance_id !== this.profiles.instanceId) fail('GENERATION_INSTANCE_CHANGED');
    const previous = [...this.#mutations.values()].find((entry) => entry.mutation.request.idempotency_key === mutation.request.idempotency_key
      && entry.mutation.operation === mutation.operation);
    if (previous) {
      if (!same(previous.mutation, mutation)) fail('GENERATION_REQUEST_CHANGED');
      if (previous.busy) fail('GENERATION_BUSY');
      return previous.result!;
    }
    if (this.pending(this.config(mutation))) fail('GENERATION_PROFILE_OUTCOME_PENDING');
    if (this.#mutations.size >= 256) fail('GENERATION_CAPACITY');
    const entry: MutationEntry = { handle: randomUUID(), mutation: freezeLifecycle(mutation), busy: true };
    this.#mutations.set(entry.handle, entry);
    this.retire(this.config(mutation));
    try { await this.persistProfiles(); this.open(); }
    catch (error) { entry.busy = false; throw error; }
    return this.dispatchMutation(entry, false);
  }
  private async dispatchMutation(entry: MutationEntry, resolve: boolean): Promise<ProfileMutationOutcome> {
    entry.busy = true;
    const { mutation } = entry;
    try {
      try {
        const result = mutation.operation === 'register'
          ? await this.profiles[resolve ? 'resolveRegister' : 'register']({ ...mutation.request, instance_id: this.profiles.instanceId })
          : await this.profiles[resolve ? 'resolveRevoke' : 'revoke']({ ...mutation.request, instance_id: this.profiles.instanceId });
        this.#codec.validate('MutationResult', result);
        if (result.instance_id !== this.profiles.instanceId) fail('GENERATION_EVIDENCE_MISMATCH');
        entry.result = result.receipt ? freezeLifecycle({ handle: entry.handle, outcome: 'observed', result })
          : freezeLifecycle({ handle: entry.handle, outcome: 'unknown', code: 'GENERATION_PROFILE_RESOLVE_REQUIRED' });
      } catch (error) {
        const rejected = error instanceof DesktopProfilesHttpError && error.status >= 400 && error.status < 500;
        entry.result = freezeLifecycle({ handle: entry.handle, outcome: rejected ? 'rejected' : 'unknown',
          code: rejected ? error.code : 'GENERATION_PROFILE_RESOLVE_REQUIRED' });
      }
      await this.persistProfiles();
      if (mutation.operation === 'register' && entry.result.outcome === 'observed'
        && entry.result.result.selection_mode === 'current_on_prepare' && entry.result.result.record!.status === 'current'
        && this.modeMatches(entry.result.result.record!) && !this.#closed) {
        this.bind(entry.result.result.record!, mutation.credential);
      }
      return entry.result;
    } finally { entry.busy = false; }
  }
}

export class NativeDesktopAgent extends RetainedDesktopAgent<PrepareRequest, PreparedGeneration> {
  constructor(profiles: ProfilesPort, generation: GenerationPort, options: NativeDesktopAgentOptions) {
    super(profiles, generation, options, 'budget.v1', (port, settings) => new NativeGenerationBroker(port, settings));
  }
}

/** Explicit logical composition; mixed historical receipts never grant a new logical Send. */
export class LogicalDesktopAgent extends RetainedDesktopAgent<LogicalPrepareRequest, LogicalPreparedGeneration> {
  constructor(profiles: LogicalProfilesPort | CombinedProfilesPort | CompactionProfilesPort, generation: GenerationPort<LogicalPrepareRequest, LogicalPreparedGeneration>,
    options: LogicalDesktopAgentOptions, combined: boolean | 'desktop-profiles.v4' = false) {
    super(profiles, generation, options, 'loop_only.v1', (port, settings) => new LogicalGenerationBroker(port, settings), combined);
  }
}
