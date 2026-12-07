import { randomUUID } from 'node:crypto';
import type { GenerationCredentialSource } from '../../shared/generationCredentials.js';
import { generationCredentialSource, requireGenerationCredentialTarget } from './generationCredentials.js';
import { NativeGenerationBroker, type GenerationPort, type NativeGenerationOptions,
  type PreparedNativeGeneration, type NativeGenerationResult } from './generationBroker.js';
import { GenerationCodec, GenerationError, type GenerationStatus, type PrepareRequest, type PreparedGeneration,
  type ResolveRequest } from './generationCodec.js';
import { ProfilesCodec, type ProfileRecord, type RegisterRequest, type RevokeRequest,
  type MutationResult } from './profilesCodec.js';
import { DesktopProfilesHttpError } from './profileClient.js';
import type { DesktopProfilesClient } from './profileClient.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';

type ProfilesPort = Pick<DesktopProfilesClient, 'instanceId' | 'register' | 'resolveRegister' | 'revoke' | 'resolveRevoke' | 'get'>;
type NativeOptions = Omit<NativeGenerationOptions, 'credentialBindings'>;
type Mutation = { readonly operation: 'register'; readonly request: RegisterRequest; readonly credential: GenerationCredentialSource }
  | { readonly operation: 'revoke'; readonly request: RevokeRequest };
interface MutationEntry { readonly handle: string; readonly mutation: Mutation; busy: boolean; result?: ProfileMutationOutcome }
export type ProfileMutationOutcome = { readonly handle: string; readonly outcome: 'observed'; readonly result: MutationResult }
  | { readonly handle: string; readonly outcome: 'unknown' | 'rejected'; readonly code: string };
interface Selection { readonly record: ProfileRecord; readonly credential: GenerationCredentialSource; readonly broker: NativeGenerationBroker }
interface IntentEntry {
  readonly broker: NativeGenerationBroker; readonly configId: string; readonly original: PreparedNativeGeneration;
  readonly reference: ResolveRequest;
  confirmationId?: string;
}
const same = (left: unknown, right: unknown): boolean => canonicalLifecycleJson(left) === canonicalLifecycleJson(right);
function fail(code: string): never { throw new GenerationError(code); }

/** Main-only composition. Only registered exact profile/credential metadata supplies a binding. */
export class NativeDesktopAgent {
  readonly #codec = new ProfilesCodec();
  readonly #generationCodec = new GenerationCodec();
  readonly #selections = new Map<string, Selection>();
  readonly #mutations = new Map<string, MutationEntry>();
  readonly #intents = new Map<string, IntentEntry>();
  readonly #revisions = new Map<string, number>();
  #revision = 0;
  #closed = false;

  constructor(private readonly profiles: ProfilesPort, private readonly generation: GenerationPort,
    private readonly options: NativeOptions) {
    if (profiles.instanceId !== generation.instanceId) fail('GENERATION_INSTANCE_CHANGED');
  }

  /** No secret is read by configuration registration, selection or receipt resolution. */
  register(request: RegisterRequest, credentialSource: string | GenerationCredentialSource): Promise<ProfileMutationOutcome> {
    this.#codec.validate('RegisterRequest', request);
    const credential = generationCredentialSource(credentialSource);
    requireGenerationCredentialTarget(credential, { endpoint: request.proposal.endpoint,
      api_profile: request.proposal.provider_id === 'openai' ? 'openai.responses.v1' : 'deepseek.chat-completions.v1',
      purpose: 'generation', trusted_local_development: false });
    return this.mutate({ operation: 'register', request: structuredClone(request), credential });
  }

  revokeProfile(request: RevokeRequest): Promise<ProfileMutationOutcome> {
    this.#codec.validate('RevokeRequest', request);
    return this.mutate({ operation: 'revoke', request: structuredClone(request) });
  }

  /** Lost mutation replies are queried with their original key/body, never automatically resent. */
  async resolveMutation(handle: string): Promise<ProfileMutationOutcome> {
    this.open();
    const entry = this.#mutations.get(handle);
    if (!entry) fail('GENERATION_HANDLE_INVALID');
    if (entry.busy) fail('GENERATION_BUSY');
    if (entry.result?.outcome === 'observed' || entry.result?.outcome === 'rejected') return entry.result;
    return this.dispatchMutation(entry, true);
  }

  /** Reopening requires main's original full record and credential mapping plus a fresh exact backend observation. */
  async selectProfile(record: ProfileRecord, credentialSource: string | GenerationCredentialSource): Promise<void> {
    this.open();
    this.#codec.validate('ProfileRecord', record);
    const credential = generationCredentialSource(credentialSource);
    requireGenerationCredentialTarget(credential, record.provider_binding);
    const original = freezeLifecycle(structuredClone(record));
    const configId = original.proposal.config_id;
    if (this.pending(configId)) fail('GENERATION_PROFILE_OUTCOME_PENDING');
    this.retire(configId);
    const revision = this.#revisions.get(configId), document = this.#revision;
    const response = await this.profiles.get({ instance_id: this.profiles.instanceId, config_id: configId, version: null });
    this.open();
    this.#codec.validate('RecordResult', response);
    if (this.#revisions.get(configId) !== revision || this.#revision !== document || this.pending(configId)
      || response.instance_id !== this.profiles.instanceId || response.selection_mode !== 'current_on_prepare'
      || !same(response.record, original) || original.status !== 'current') fail('GENERATION_CONFIG_UNTRUSTED');
    this.bind(original, credential);
  }

  async prepare(configId: string, request: PrepareRequest): Promise<PreparedNativeGeneration> {
    this.open();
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
    const entry = this.intent(handle);
    if (this.#selections.get(entry.configId)?.broker !== entry.broker || this.pending(entry.configId)) fail('GENERATION_CONFIG_UNTRUSTED');
    return entry.broker.confirm(handle);
  }

  start(handle: string): Promise<NativeGenerationResult> {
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

  private open(): void { if (this.#closed) fail('GENERATION_CLOSED'); }
  private intent(handle: string): IntentEntry {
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
  private bind(record: ProfileRecord, credential: GenerationCredentialSource): void {
    this.retire(record.proposal.config_id);
    const original = freezeLifecycle(structuredClone(record));
    const broker = new NativeGenerationBroker({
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
  private matches(record: ProfileRecord, summary: PreparedGeneration): void {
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
    const entry: MutationEntry = { handle: randomUUID(), mutation: freezeLifecycle(mutation), busy: false };
    this.#mutations.set(entry.handle, entry);
    this.retire(this.config(mutation));
    return this.dispatchMutation(entry, false);
  }
  private async dispatchMutation(entry: MutationEntry, resolve: boolean): Promise<ProfileMutationOutcome> {
    entry.busy = true;
    const { mutation } = entry;
    try {
      const result = mutation.operation === 'register'
        ? await this.profiles[resolve ? 'resolveRegister' : 'register'](mutation.request)
        : await this.profiles[resolve ? 'resolveRevoke' : 'revoke'](mutation.request);
      this.#codec.validate('MutationResult', result);
      if (result.instance_id !== this.profiles.instanceId) fail('GENERATION_EVIDENCE_MISMATCH');
      if (!result.receipt) return entry.result = freezeLifecycle({ handle: entry.handle, outcome: 'unknown', code: 'GENERATION_PROFILE_RESOLVE_REQUIRED' });
      if (mutation.operation === 'register' && result.selection_mode === 'current_on_prepare' && result.record!.status === 'current' && !this.#closed) {
        this.bind(result.record!, mutation.credential);
      }
      return entry.result = freezeLifecycle({ handle: entry.handle, outcome: 'observed', result });
    } catch (error) {
      const rejected = error instanceof DesktopProfilesHttpError && error.status >= 400 && error.status < 500;
      return entry.result = freezeLifecycle({ handle: entry.handle, outcome: rejected ? 'rejected' : 'unknown',
        code: rejected ? error.code : 'GENERATION_PROFILE_RESOLVE_REQUIRED' });
    } finally { entry.busy = false; }
  }
}
