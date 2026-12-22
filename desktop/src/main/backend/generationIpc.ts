import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import { createHash, randomUUID } from 'node:crypto';
import type { BackendHttpTransport } from './httpTransport.js';
import type { GenerationPort, NativeGenerationOptions, PreparedNativeGeneration } from './generationBroker.js';
import { checkContractJson } from './contractJson.js';
import { AUTOMATIC_HISTORY_CAPABILITY, GenerationCodec, LogicalGenerationCodec, GenerationError, type PrepareRequest, type PreparedGeneration,
  type LogicalPrepareRequest, type LogicalPreparedGeneration } from './generationCodec.js';
import { GenerationWorkspaceSelection } from './generationSelection.js';
import { generationCredentialSource, requireGenerationCredentialTarget, type GenerationCredentialReader } from './generationCredentials.js';
import type { GenerationCredentialSource } from '../../shared/generationCredentials.js';
import type { GenerationProfileJournalPort, ProfileJournalEntry } from './generationProfileJournal.js';
import { validateAttemptJournal, type GenerationAttemptJournalPort, type GenerationAttemptRecord } from './generationAttemptJournal.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';
import type { NativeDesktopAgent, ProfileMutationOutcome } from './nativeDesktopAgent.js';
import { canonicalProfileEndpoint, ProfilesCodec, LogicalProfilesCodec, CombinedProfilesCodec, CompactionProfilesCodec, type RegisterRequest, type RevokeRequest } from './profilesCodec.js';
import type { DesktopProfileClient } from './profileClient.js';
import type { GenerationAttemptView, GenerationPrepareInput, LegacyGenerationPrepareInput, GenerationProfileMutationView, GenerationProfileProposal,
  GenerationProfileView, GenerationProfileInspection, NativeGenerationState } from '../../shared/nativeGeneration.js';

type RequestDocument = PrepareRequest | LogicalPrepareRequest;
type PreparedDocument = PreparedGeneration | LogicalPreparedGeneration;
type MainAgent<Request extends RequestDocument, Prepared extends PreparedDocument> = Omit<NativeDesktopAgent, 'prepare'> & {
  prepare(configId: string, request: Request): Promise<PreparedNativeGeneration<Prepared>>;
};
export interface GenerationIpcBackend<Request extends RequestDocument = PrepareRequest, Prepared extends PreparedDocument = PreparedGeneration> {
  readonly profileProtocol?: 'desktop-profiles.v2' | 'desktop-profiles.v3' | 'desktop-profiles.v4';
  profilesClient(): Pick<DesktopProfileClient, 'instanceId' | 'get'> | undefined;
  generationClient(): GenerationPort<Request, Prepared> | undefined;
  workbenchTransport(write: boolean): BackendHttpTransport | undefined;
  createNativeAgent(options: Pick<NativeGenerationOptions, 'context' | 'resolveCredential' | 'beforeCredential' | 'showMessageBox'>
    & { readonly profileJournal?: GenerationProfileJournalPort }): MainAgent<Request, Prepared>;
}
interface Binding<Request extends RequestDocument, Prepared extends PreparedDocument> {
  readonly backend: GenerationIpcBackend<Request, Prepared>;
  readonly instanceId: string;
  readonly client: GenerationPort<Request, Prepared>;
  readonly profiles: NonNullable<ReturnType<GenerationIpcBackend['profilesClient']>>;
  readonly connection: BackendHttpTransport;
  readonly selection: GenerationWorkspaceSelection;
  readonly agent: MainAgent<Request, Prepared>;
  restored: boolean;
}
interface Mutation {
  readonly fingerprint: string;
  readonly requestId: string;
  readonly configId: string;
  readonly credential?: GenerationCredentialSource;
  result?: GenerationProfileMutationView;
}
interface Attempt<Request extends RequestDocument> {
  record: GenerationAttemptRecord;
  readonly request?: Request;
  readonly restored: boolean;
  brokerHandle?: string;
  failureCode?: string;
}
const channels = ['state', 'invalidate-selection', 'inspect-profile', 'select-workspace', 'register-profile', 'revoke-profile', 'resolve-profile',
  'prepare-run', 'send-run', 'confirm-run', 'resolve-run', 'revoke-run'] as const;
type Channel = typeof channels[number];
const idPattern = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;
function fail(code: string): never { throw new GenerationError(code); }
function identifier(value: unknown): asserts value is string {
  if (typeof value !== 'string' || !idPattern.test(value)) fail('GENERATION_INVALID_REQUEST');
}
function object(value: unknown, fields: readonly string[], optional: readonly string[] = []): Record<string, unknown> {
  checkContractJson(value, { maxBytes: 16_384, maxNodes: 2000, maxDepth: 16 });
  if (!value || typeof value !== 'object' || Array.isArray(value)
    || fields.some((key) => !Object.hasOwn(value, key))
    || Object.keys(value).some((key) => !fields.includes(key) && !optional.includes(key))) fail('GENERATION_INVALID_REQUEST');
  return value as Record<string, unknown>;
}

/** Fixed main-only composition. IPC never accepts secrets, endpoint transports or confirmation documents. */
class RetainedGenerationIpc<Request extends RequestDocument, Prepared extends PreparedDocument> {
  readonly #profiles = new Map<string, GenerationProfileView>();
  readonly #mutations = new Map<string, Mutation>();
  readonly #attempts = new Map<string, Attempt<Request>>();
  readonly #profileCodec: ProfilesCodec | LogicalProfilesCodec;
  readonly #generationCodec: GenerationCodec | LogicalGenerationCodec;
  #binding: Binding<Request, Prepared> | undefined;
  #busy = false;
  #closed = false;
  #revision = 0;
  #attemptFault = false;

  constructor(private readonly ipc: Pick<IpcMain, 'handle' | 'removeHandler'>,
    private readonly valid: (event: IpcMainInvokeEvent) => boolean,
    private readonly backend: () => GenerationIpcBackend<Request, Prepared> | undefined,
    private readonly document: () => object | null,
    private readonly credentials: Pick<GenerationCredentialReader, 'read'> | undefined,
    private readonly profileJournal: GenerationProfileJournalPort | undefined,
    private readonly attemptJournal: GenerationAttemptJournalPort | undefined,
    private readonly logical: boolean,
    private readonly showMessageBox: NativeGenerationOptions['showMessageBox']) {
    this.#profileCodec = logical ? new LogicalProfilesCodec() : new ProfilesCodec();
    this.#generationCodec = logical ? new LogicalGenerationCodec() : new GenerationCodec();
    for (const channel of channels) ipc.handle(`generation:${channel}`,
      (event, ...args: unknown[]) => this.invoke(event, channel, args));
  }

  resetRenderer(): void {
    this.#revision += 1;
    this.#binding?.selection.invalidate();
    this.#binding?.agent.invalidate();
  }
  close(): void {
    this.#closed = true;
    this.resetRenderer();
    this.#binding?.selection.close();
    this.#binding?.agent.close();
    for (const channel of channels) this.ipc.removeHandler(`generation:${channel}`);
  }

  private bind(): Binding<Request, Prepared> {
    if (this.#closed || !this.document()) fail('GENERATION_UNAVAILABLE');
    const backend = this.backend(), client = backend?.generationClient(), connection = backend?.workbenchTransport(false);
    const profiles = backend?.profilesClient();
    if (!backend || !client || !connection || !profiles) fail('GENERATION_UNAVAILABLE');
    if (this.#binding) {
      if (this.#binding.backend !== backend || this.#binding.instanceId !== client.instanceId
        || this.#binding.client !== client || this.#binding.profiles !== profiles
        || this.#binding.connection !== connection) fail('GENERATION_INSTANCE_CHANGED');
      return this.#binding;
    }
    let agent: MainAgent<Request, Prepared> | undefined;
    const selection = new GenerationWorkspaceSelection(() => {
      const document = this.document();
      return document && this.backend() === backend && backend.generationClient() === client
        && backend.profilesClient() === profiles
        && backend.workbenchTransport(false) === connection
        ? { instanceId: client.instanceId, document, connection } : null;
    }, () => { agent?.invalidate(); });
    agent = backend.createNativeAgent({ context: () => selection.current()?.context ?? null,
      ...(this.showMessageBox ? { showMessageBox: this.showMessageBox } : {}),
      ...(this.credentials ? { resolveCredential: this.credentials.read.bind(this.credentials) } : {}),
      beforeCredential: async (handle, confirmationId) => {
        const entry = [...this.#attempts.values()].find((item) => item.brokerHandle === handle);
        if (!entry || entry.restored || !entry.record.sendAttempted) fail('GENERATION_RESOLVE_ONLY');
        entry.record = freezeLifecycle({ ...entry.record, confirmationId });
        await this.persistAttempts();
      },
      ...(this.profileJournal ? { profileJournal: this.profileJournal } : {}) });
    return this.#binding = { backend, instanceId: client.instanceId, client, profiles, connection, selection, agent, restored: false };
  }

  private async restore(binding: Binding<Request, Prepared>): Promise<void> {
    if (binding.restored) return;
    const entries = await binding.agent.restoreProfiles();
    for (const entry of entries) {
      const { mutation } = entry;
      const registration = mutation.operation === 'register';
      const request = this.originalInput(entry);
      const channel = registration ? 'register-profile' : 'revoke-profile';
      const item: Mutation = { requestId: request.requestId, configId: request.configId,
        fingerprint: canonicalLifecycleJson({ channel, input: request }),
        ...(registration ? { credential: mutation.credential } : {}) };
      this.#mutations.set(`${channel}:${request.requestId}`, item);
      this.#profiles.delete(request.configId);
      this.mutationResult(item, entry.result ?? { handle: entry.handle, outcome: 'unknown', code: 'GENERATION_PROFILE_RESOLVE_REQUIRED' });
    }
    try {
      const attempts = validateAttemptJournal(await this.attemptJournal?.load() ?? []);
      for (const record of attempts) {
        // Stored observations do not restore a broker, credential binding or confirmation authority.
        this.#attempts.set(record.view.requestId, { restored: true, record: freezeLifecycle({ ...record,
          view: { ...record.view, outcome: record.view.outcome === 'prepared' ? 'unknown' : record.view.outcome } }) });
      }
    } catch { this.#attemptFault = true; fail('GENERATION_ATTEMPT_STORAGE_FAILED'); }
    binding.restored = true;
  }

  private async persistAttempts(): Promise<void> {
    if (this.#attemptFault) fail('GENERATION_ATTEMPT_STORAGE_FAILED');
    if (!this.attemptJournal) return;
    try { await this.attemptJournal.save([...this.#attempts.values()].map((entry) => entry.record)); }
    catch {
      this.#attemptFault = true;
      this.#binding?.agent.invalidate();
      fail('GENERATION_ATTEMPT_STORAGE_FAILED');
    }
  }

  private originalInput({ mutation }: ProfileJournalEntry) {
    const requestId = mutation.request.idempotency_key;
    if (mutation.operation === 'revoke') return { requestId, configId: mutation.request.config_id, expectedVersion: mutation.request.expected_version };
    const value = mutation.request.proposal;
    return { requestId, configId: value.config_id, expectedVersion: value.expected_version, providerId: value.provider_id,
      endpoint: canonicalProfileEndpoint(value.endpoint), modelId: value.model_id, credential: mutation.credential,
      thinking: value.thinking, streaming: value.streaming };
  }

  private state(): NativeGenerationState {
    return freezeLifecycle({ profiles: [...this.#profiles.values()],
      mutations: [...this.#mutations.values()].flatMap((entry) => entry.result ? [entry.result] : []),
      attempts: [...this.#attempts.values()].map((entry) => entry.record.view) });
  }
  private async invoke(event: IpcMainInvokeEvent, channel: Channel, args: unknown[]) {
    if (this.#closed || !this.valid(event) || args.length !== (channel === 'state' || channel === 'invalidate-selection' ? 0 : 1)) {
      return { ok: false, code: 'GENERATION_INVALID_REQUEST' };
    }
    if (channel === 'invalidate-selection') {
      this.resetRenderer();
      return { ok: true, value: null };
    }
    if (channel === 'confirm-run') return { ok: false, code: 'GENERATION_SEND_REQUIRED' };
    const revision = this.#revision, document = this.document();
    if (channel === 'select-workspace') {
      try {
        const selection = object(args[0], ['workspaceId', 'sessionId']);
        identifier(selection.workspaceId); identifier(selection.sessionId);
      } catch { return { ok: false, code: 'GENERATION_INVALID_REQUEST' }; }
      // Selection changes invalidate pending preparation/start even while its invocation is pending.
      this.#binding?.selection.invalidate();
    }
    if (this.#busy) return { ok: false, code: 'GENERATION_BUSY' };
    this.#busy = true;
    try {
      const binding = this.bind();
      await this.restore(binding);
      this.current(binding, event, revision, document);
      const value = await this.dispatch(binding, channel, args[0]);
      this.current(binding, event, revision, document);
      return { ok: true, value };
    } catch (error) {
      return { ok: false, code: error instanceof GenerationError ? error.code : 'GENERATION_REQUEST_FAILED' };
    } finally { this.#busy = false; }
  }

  private current(binding: Binding<Request, Prepared>, event: IpcMainInvokeEvent, revision: number, document: object | null): void {
    if (revision !== this.#revision || document !== this.document() || !this.valid(event)
      || this.backend() !== binding.backend || binding.backend.generationClient() !== binding.client
      || binding.backend.profilesClient() !== binding.profiles
      || binding.backend.workbenchTransport(false) !== binding.connection || this.#closed) fail('GENERATION_DOCUMENT_CHANGED');
  }

  private async dispatch(binding: Binding<Request, Prepared>, channel: Channel, input: unknown): Promise<unknown> {
    const agent = binding.agent;
    if (channel === 'state') return this.state();
    if (channel === 'inspect-profile') return this.inspectProfile(binding, input);
    if (channel === 'select-workspace') {
      const value = object(input, ['workspaceId', 'sessionId']);
      identifier(value.workspaceId); identifier(value.sessionId);
      const selected = await binding.selection.select(value.workspaceId, value.sessionId);
      return { selectionId: selected.context.confirmationScope };
    }
    if (channel === 'register-profile' || channel === 'revoke-profile') return this.mutate(binding, channel, input);
    if (channel === 'resolve-profile') {
      identifier(input);
      const mutation = [...this.#mutations.values()].find((entry) => entry.result?.handle === input);
      if (!mutation) fail('GENERATION_HANDLE_INVALID');
      if (mutation.result?.outcome !== 'unknown') return mutation.result;
      return this.mutationResult(mutation, await agent.resolveMutation(input));
    }
    if (channel === 'prepare-run') return this.prepared(binding, this.prepareEntry(binding, input));
    if (channel === 'send-run') return this.send(binding, input);
    let handle: string;
    let requestId: string | undefined;
    if (channel === 'revoke-run') {
      const value = object(input, ['handle', 'requestId']);
      identifier(value.handle); identifier(value.requestId); handle = value.handle; requestId = value.requestId;
    } else { identifier(input); handle = input; }
    const entry = [...this.#attempts.values()].find((item) => item.record.view.handle === handle);
    if (!entry) fail('GENERATION_HANDLE_INVALID');
    const view = entry.record.view;
    if (!view.status) fail('GENERATION_PREPARE_UNRESOLVED');
    if (channel === 'revoke-run' && entry.restored) fail('GENERATION_RESOLVE_ONLY');
    if (channel === 'revoke-run' && this.#attemptFault) fail('GENERATION_ATTEMPT_STORAGE_FAILED');
    const status = channel === 'resolve-run'
      ? await binding.client.resolve({ instance_id: binding.instanceId, intent: view.status.intent })
      : await agent.revokeRun(entry.brokerHandle!, requestId!);
    this.#generationCodec.validate('GenerationStatus', status);
    if (canonicalLifecycleJson(status.intent) !== canonicalLifecycleJson(view.status.intent)
      || status.instance_id !== binding.instanceId
      || (status.confirmation_id !== null && status.confirmation_id !== entry.record.confirmationId)
      || (view.status.run && canonicalLifecycleJson(status.run) !== canonicalLifecycleJson(view.status.run))
      || (status.run && (status.run.workspace_id !== view.workspaceId || status.run.session_id !== view.sessionId))) fail('GENERATION_EVIDENCE_MISMATCH');
    entry.record = freezeLifecycle({ ...entry.record, view: { ...view, outcome: 'observed', status } });
    await this.persistAttempts();
    return entry.record.view;
  }

  private async inspectProfile(binding: Binding<Request, Prepared>, input: unknown): Promise<GenerationProfileInspection> {
    const value = object(input, ['providerConfigId', 'providerId', 'endpoint', 'modelId', 'credential', 'thinking', 'streaming']);
    identifier(value.providerConfigId);
    const credential = generationCredentialSource(value.credential);
    const endpoint = canonicalProfileEndpoint(value.endpoint as string);
    // A v4 registration must not overwrite the user's original v3 profile on rollback.
    const compaction = binding.backend.profileProtocol === 'desktop-profiles.v4';
    const key = [value.providerConfigId, value.modelId];
    if (compaction) key.push(binding.backend.profileProtocol);
    const configId = `desktop_${createHash('sha256').update(canonicalLifecycleJson(key)).digest('hex')}`;
    const codec = compaction ? new CompactionProfilesCodec() : binding.backend.profileProtocol === 'desktop-profiles.v3' ? new CombinedProfilesCodec() : this.#profileCodec;
    codec.validate('Proposal', { config_id: configId, expected_version: null, provider_id: value.providerId,
      endpoint, model_id: value.modelId, credential_ref: 'unbound', thinking: value.thinking, streaming: value.streaming });
    requireGenerationCredentialTarget(credential, { endpoint, purpose: 'generation', trusted_local_development: false,
      api_profile: value.providerId === 'openai' ? 'openai.responses.v1' : 'deepseek.chat-completions.v1' });
    if (credential.kind === 'vault' && !this.credentials) fail('GENERATION_CREDENTIAL_UNAVAILABLE');
    const result = await binding.profiles.get({ instance_id: binding.instanceId, config_id: configId, version: null });
    codec.validate('RecordResult', result);
    if (result.instance_id !== binding.instanceId || (result.record && (result.record.proposal.config_id !== configId
      || result.record.status === 'historical'))) fail('GENERATION_EVIDENCE_MISMATCH');
    return freezeLifecycle({ proposal: { configId, providerId: value.providerId as 'openai' | 'deepseek', endpoint,
      modelId: value.modelId as string, credential, thinking: value.thinking as boolean, streaming: value.streaming as boolean },
    current: result.record, selectionMode: result.selection_mode });
  }

  private async mutate(binding: Binding<Request, Prepared>, channel: 'register-profile' | 'revoke-profile', input: unknown) {
    const registration = channel === 'register-profile';
    const value = object(input, registration ? ['requestId', 'configId', 'expectedVersion', 'providerId', 'endpoint',
      'modelId', 'credential', 'thinking', 'streaming'] : ['requestId', 'configId', 'expectedVersion']);
    identifier(value.requestId); identifier(value.configId);
    if (registration && (!value.credential || typeof value.credential !== 'object')) fail('GENERATION_INVALID_REQUEST');
    const normalized = registration ? { ...value, endpoint: canonicalProfileEndpoint(value.endpoint as string),
      credential: generationCredentialSource(value.credential) } : value;
    const fingerprint = canonicalLifecycleJson({ channel, input: normalized });
    const key = `${channel}:${value.requestId}`;
    const previous = this.#mutations.get(key);
    if (previous) {
      if (previous.fingerprint !== fingerprint) fail('GENERATION_REQUEST_CHANGED');
      if (!previous.result) fail('GENERATION_PROFILE_RESOLVE_REQUIRED');
      return previous.result;
    }
    if (this.#mutations.size >= 256) fail('GENERATION_CAPACITY');
    if ([...this.#mutations.values()].some((entry) => entry.configId === value.configId
      && (!entry.result || entry.result.outcome === 'unknown'))) fail('GENERATION_PROFILE_RESOLVE_REQUIRED');
    const codec = this.#profileCodec;
    let register: RegisterRequest | undefined;
    let revoke: RevokeRequest | undefined;
    let credential: GenerationCredentialSource | undefined;
    if (registration) {
      const request = value as unknown as GenerationProfileProposal;
      if (!request.credential || typeof request.credential !== 'object') fail('GENERATION_INVALID_REQUEST');
      credential = generationCredentialSource(request.credential);
      if (credential.kind === 'vault' && !this.credentials) fail('GENERATION_CREDENTIAL_UNAVAILABLE');
      register = { instance_id: binding.instanceId, idempotency_key: request.requestId, proposal: {
        config_id: request.configId, expected_version: request.expectedVersion, provider_id: request.providerId,
        endpoint: canonicalProfileEndpoint(request.endpoint), model_id: request.modelId, credential_ref: randomUUID(),
        thinking: request.thinking, streaming: request.streaming,
      } };
      codec.validate('RegisterRequest', register);
      requireGenerationCredentialTarget(credential, { endpoint: register.proposal.endpoint,
        api_profile: register.proposal.provider_id === 'openai' ? 'openai.responses.v1' : 'deepseek.chat-completions.v1',
        purpose: 'generation', trusted_local_development: false });
    } else {
      revoke = { instance_id: binding.instanceId, idempotency_key: value.requestId,
        config_id: value.configId, expected_version: value.expectedVersion as number };
      codec.validate('RevokeRequest', revoke);
    }
    const mutation: Mutation = { fingerprint, requestId: value.requestId, configId: value.configId,
      ...(credential ? { credential } : {}) };
    this.#mutations.set(key, mutation);
    this.#profiles.delete(mutation.configId);
    try {
      return this.mutationResult(mutation, register
        ? await binding.agent.register(register, mutation.credential!) : await binding.agent.revokeProfile(revoke!));
    } catch (error) {
      const retained = binding.agent.profileHistory().find((entry) => entry.mutation.operation === (registration ? 'register' : 'revoke')
        && entry.mutation.request.idempotency_key === mutation.requestId);
      if (retained) mutation.result = freezeLifecycle({ requestId: mutation.requestId, configId: mutation.configId,
        handle: retained.handle, outcome: 'unknown', code: 'GENERATION_PROFILE_STORAGE_FAILED' });
      throw error;
    }
  }
  private mutationResult(entry: Mutation, result: ProfileMutationOutcome): GenerationProfileMutationView {
    if (result.outcome === 'observed' && entry.credential && result.result.selection_mode === 'current_on_prepare'
      && result.result.record?.status === 'current'
      && (this.#binding?.backend.profileProtocol === 'desktop-profiles.v4') === ('compaction_policy' in result.result.record)
      && (this.logical
        ? 'limits_mode' in result.result.record && result.result.record.limits_mode === 'loop_only.v1'
        : !('limits_mode' in result.result.record))) {
      this.#profiles.set(entry.configId, freezeLifecycle({ record: result.result.record, credential: entry.credential }));
    }
    return entry.result = freezeLifecycle({ requestId: entry.requestId, configId: entry.configId,
      handle: result.handle, outcome: result.outcome, code: result.outcome === 'observed' ? null : result.code });
  }

  private prepareEntry(binding: Binding<Request, Prepared>, input: unknown): Attempt<Request> {
    const value = object(input, ['requestId', 'selectionId', 'configId', 'text', this.logical ? 'maxLoops' : 'budget'],
      this.logical ? [] : ['sourceMessageIds']);
    identifier(value.requestId); identifier(value.selectionId); identifier(value.configId);
    const request = value as unknown as GenerationPrepareInput | LegacyGenerationPrepareInput;
    const fingerprint = createHash('sha256').update(canonicalLifecycleJson(input)).digest('hex');
    let entry = this.#attempts.get(request.requestId);
    if (entry && entry.record.fingerprint !== fingerprint) fail('GENERATION_REQUEST_CHANGED');
    if (entry?.restored) return entry;
    if (this.#attemptFault) fail('GENERATION_ATTEMPT_STORAGE_FAILED');
    const selected = binding.selection.current();
    if (!selected || selected.context.confirmationScope !== request.selectionId) fail('GENERATION_SELECTION_CHANGED');
    const profile = this.#profiles.get(request.configId);
    if (!profile) fail('GENERATION_CONFIG_UNTRUSTED');
    if (!entry) {
      if (this.#attempts.size >= 256) fail('GENERATION_CAPACITY');
      const model = profile.record.model_profile;
      entry = { restored: false, record: freezeLifecycle({ fingerprint, configId: request.configId,
        sendAttempted: false, confirmationId: null, view: { requestId: request.requestId, handle: randomUUID(),
          workspaceId: selected.context.workspaceId, sessionId: selected.context.sessionId, outcome: 'unknown', status: null } }),
        request: freezeLifecycle({ ...(this.logical ? { contract_version: AUTOMATIC_HISTORY_CAPABILITY } : {}), instance_id: binding.instanceId,
        session_id: selected.context.sessionId, idempotency_key: request.requestId,
        confirmation_scope: selected.context.confirmationScope, request: { text: request.text, execution_mode: 'controlled_local',
          model: { provider_id: model.provider_id, model_id: model.model_id, api_profile: model.api_profile,
            configuration_ref: request.configId }, ...(this.logical
              ? { contract_version: 'logical-run.v2', execution_limits: { mode: 'loop_only.v1', max_loops: (request as GenerationPrepareInput).maxLoops } }
              : { budget: structuredClone((request as LegacyGenerationPrepareInput).budget) }),
          ...(this.logical ? { history_selection: 'automatic.v1' as const } :
            { source_message_ids: structuredClone(('sourceMessageIds' in request ? request.sourceMessageIds : undefined) ?? []) }) } }) as Request };
      this.#generationCodec.validate('PrepareRequest', entry.request);
      this.#attempts.set(request.requestId, entry);
    }
    return entry;
  }

  private async prepared(binding: Binding<Request, Prepared>, entry: Attempt<Request>): Promise<GenerationAttemptView> {
    if (entry.restored || entry.record.view.status) return entry.record.view;
    if (entry.failureCode) fail(entry.failureCode);
    try {
      await this.persistAttempts();
      const item = await binding.agent.prepare(entry.record.configId, entry.request!);
      entry.brokerHandle = item.handle;
      entry.record = freezeLifecycle({ ...entry.record,
        view: { ...entry.record.view, outcome: 'prepared', status: item.summary.status } });
      await this.persistAttempts();
      return entry.record.view;
    } catch (error) {
      entry.failureCode = error instanceof GenerationError ? error.code : 'GENERATION_REQUEST_FAILED';
      throw error;
    }
  }

  private async send(binding: Binding<Request, Prepared>, input: unknown): Promise<GenerationAttemptView> {
    const entry = this.prepareEntry(binding, input);
    if (entry.restored || entry.record.sendAttempted) return entry.record.view;
    entry.record = freezeLifecycle({ ...entry.record, sendAttempted: true });
    try {
      if (entry.record.view.status) await this.persistAttempts();
      const prepared = await this.prepared(binding, entry);
      const result = await binding.agent.start(entry.brokerHandle!);
      entry.record = freezeLifecycle({ ...entry.record, view: { ...prepared, outcome: result.outcome,
        status: result.outcome === 'observed' ? result.status : prepared.status } });
      await this.persistAttempts();
      return entry.record.view;
    } catch (error) {
      entry.failureCode = error instanceof GenerationError ? error.code : 'GENERATION_REQUEST_FAILED';
      entry.record = freezeLifecycle({ ...entry.record, view: { ...entry.record.view, outcome: 'unknown' } });
      throw error;
    }
  }
}

type Ipc = Pick<IpcMain, 'handle' | 'removeHandler'>;
type Sender = (event: IpcMainInvokeEvent) => boolean;
type Credentials = Pick<GenerationCredentialReader, 'read'>;
export class NativeGenerationIpc extends RetainedGenerationIpc<PrepareRequest, PreparedGeneration> {
  constructor(ipc: Ipc, valid: Sender, backend: () => GenerationIpcBackend | undefined, document: () => object | null,
    credentials?: Credentials, profiles?: GenerationProfileJournalPort, attempts?: GenerationAttemptJournalPort, showMessageBox?: NativeGenerationOptions['showMessageBox']) {
    super(ipc, valid, backend, document, credentials, profiles, attempts, false, showMessageBox);
  }
}

export class LogicalGenerationIpc extends RetainedGenerationIpc<LogicalPrepareRequest, LogicalPreparedGeneration> {
  constructor(ipc: Ipc, valid: Sender, backend: () => GenerationIpcBackend<LogicalPrepareRequest, LogicalPreparedGeneration> | undefined,
    document: () => object | null, credentials?: Credentials, profiles?: GenerationProfileJournalPort, attempts?: GenerationAttemptJournalPort, showMessageBox?: NativeGenerationOptions['showMessageBox']) {
    super(ipc, valid, backend, document, credentials, profiles, attempts, true, showMessageBox);
  }
}
