import type { IpcMain, IpcMainInvokeEvent } from 'electron';
import { randomUUID } from 'node:crypto';
import type { ApplicationBackend } from './applicationBackend.js';
import { checkContractJson } from './contractJson.js';
import { GenerationCodec, GenerationError, type PrepareRequest } from './generationCodec.js';
import { GenerationWorkspaceSelection } from './generationSelection.js';
import { generationCredentialSource, requireGenerationCredentialTarget, type GenerationCredentialReader } from './generationCredentials.js';
import type { GenerationCredentialSource } from '../../shared/generationCredentials.js';
import { canonicalLifecycleJson, freezeLifecycle } from './lifecycleCodec.js';
import type { NativeDesktopAgent, ProfileMutationOutcome } from './nativeDesktopAgent.js';
import { canonicalProfileEndpoint, ProfilesCodec, type RegisterRequest, type RevokeRequest } from './profilesCodec.js';
import type { GenerationAttemptView, GenerationPrepareInput, GenerationProfileMutationView, GenerationProfileProposal,
  GenerationProfileView, NativeGenerationState } from '../../shared/nativeGeneration.js';

type Backend = Pick<ApplicationBackend, 'profilesClient' | 'generationClient' | 'workbenchTransport' | 'createNativeAgent'>;
interface Binding {
  readonly backend: Backend;
  readonly instanceId: string;
  readonly client: NonNullable<ReturnType<Backend['generationClient']>>;
  readonly profiles: NonNullable<ReturnType<Backend['profilesClient']>>;
  readonly connection: NonNullable<ReturnType<Backend['workbenchTransport']>>;
  readonly selection: GenerationWorkspaceSelection;
  readonly agent: NativeDesktopAgent;
}
interface Mutation {
  readonly fingerprint: string;
  readonly requestId: string;
  readonly configId: string;
  readonly credential?: GenerationCredentialSource;
  result?: GenerationProfileMutationView;
}
interface Attempt {
  readonly fingerprint: string;
  readonly request: PrepareRequest;
  readonly configId: string;
  result?: GenerationAttemptView;
  sendAttempted?: boolean;
  failureCode?: string;
}
const channels = ['state', 'select-workspace', 'register-profile', 'revoke-profile', 'resolve-profile',
  'prepare-run', 'send-run', 'confirm-run', 'resolve-run', 'revoke-run'] as const;
type Channel = typeof channels[number];
const idPattern = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;
function fail(code: string): never { throw new GenerationError(code); }
function identifier(value: unknown): asserts value is string {
  if (typeof value !== 'string' || !idPattern.test(value)) fail('GENERATION_INVALID_REQUEST');
}
function object(value: unknown, fields: readonly string[]): Record<string, unknown> {
  checkContractJson(value, { maxBytes: 16_384, maxNodes: 2000, maxDepth: 16 });
  if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).length !== fields.length
    || Object.keys(value).some((key) => !fields.includes(key))) fail('GENERATION_INVALID_REQUEST');
  return value as Record<string, unknown>;
}

/** Fixed main-only composition. IPC never accepts secrets, endpoint transports or confirmation documents. */
export class NativeGenerationIpc {
  readonly #profiles = new Map<string, GenerationProfileView>();
  readonly #mutations = new Map<string, Mutation>();
  readonly #attempts = new Map<string, Attempt>();
  #binding: Binding | undefined;
  #busy = false;
  #closed = false;
  #revision = 0;

  constructor(private readonly ipc: Pick<IpcMain, 'handle' | 'removeHandler'>,
    private readonly valid: (event: IpcMainInvokeEvent) => boolean,
    private readonly backend: () => Backend | undefined,
    private readonly document: () => object | null,
    private readonly credentials?: Pick<GenerationCredentialReader, 'read'>) {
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

  private bind(): Binding {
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
    let agent: NativeDesktopAgent | undefined;
    const selection = new GenerationWorkspaceSelection(() => {
      const document = this.document();
      return document && this.backend() === backend && backend.generationClient() === client
        && backend.profilesClient() === profiles
        && backend.workbenchTransport(false) === connection
        ? { instanceId: client.instanceId, document, connection } : null;
    }, () => { agent?.invalidate(); });
    agent = backend.createNativeAgent({ context: () => selection.current()?.context ?? null,
      ...(this.credentials ? { resolveCredential: this.credentials.read.bind(this.credentials) } : {}) });
    return this.#binding = { backend, instanceId: client.instanceId, client, profiles, connection, selection, agent };
  }

  private state(): NativeGenerationState {
    return freezeLifecycle({ profiles: [...this.#profiles.values()],
      mutations: [...this.#mutations.values()].flatMap((entry) => entry.result ? [entry.result] : []),
      attempts: [...this.#attempts.values()].flatMap((entry) => entry.result ? [entry.result] : []) });
  }
  private async invoke(event: IpcMainInvokeEvent, channel: Channel, args: unknown[]) {
    if (this.#closed || !this.valid(event) || args.length !== (channel === 'state' ? 0 : 1)) {
      return { ok: false, code: 'GENERATION_INVALID_REQUEST' };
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
      const value = await this.dispatch(binding, channel, args[0]);
      if (revision !== this.#revision || document !== this.document() || !this.valid(event)
        || this.backend() !== binding.backend || binding.backend.generationClient() !== binding.client
        || binding.backend.profilesClient() !== binding.profiles
        || binding.backend.workbenchTransport(false) !== binding.connection || this.#closed) fail('GENERATION_DOCUMENT_CHANGED');
      return { ok: true, value };
    } catch (error) {
      return { ok: false, code: error instanceof GenerationError ? error.code : 'GENERATION_REQUEST_FAILED' };
    } finally { this.#busy = false; }
  }

  private async dispatch(binding: Binding, channel: Channel, input: unknown): Promise<unknown> {
    const agent = binding.agent;
    if (channel === 'state') return this.state();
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
    const entry = [...this.#attempts.values()].find((item) => item.result?.handle === handle);
    if (!entry?.result) fail('GENERATION_HANDLE_INVALID');
    const status = channel === 'resolve-run' ? await agent.resolve(handle) : await agent.revokeRun(handle, requestId!);
    entry.result = freezeLifecycle({ ...entry.result, outcome: 'observed', status });
    return entry.result;
  }

  private async mutate(binding: Binding, channel: 'register-profile' | 'revoke-profile', input: unknown) {
    const registration = channel === 'register-profile';
    const value = object(input, registration ? ['requestId', 'configId', 'expectedVersion', 'providerId', 'endpoint',
      'modelId', 'credential', 'thinking', 'streaming'] : ['requestId', 'configId', 'expectedVersion']);
    identifier(value.requestId); identifier(value.configId);
    const fingerprint = canonicalLifecycleJson({ channel, input });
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
    const codec = new ProfilesCodec();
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
    return this.mutationResult(mutation, register
      ? await binding.agent.register(register, mutation.credential!) : await binding.agent.revokeProfile(revoke!));
  }
  private mutationResult(entry: Mutation, result: ProfileMutationOutcome): GenerationProfileMutationView {
    if (result.outcome === 'observed' && entry.credential && result.result.selection_mode === 'current_on_prepare'
      && result.result.record?.status === 'current') {
      this.#profiles.set(entry.configId, freezeLifecycle({ record: result.result.record, credential: entry.credential }));
    }
    return entry.result = freezeLifecycle({ requestId: entry.requestId, configId: entry.configId,
      handle: result.handle, outcome: result.outcome, code: result.outcome === 'observed' ? null : result.code });
  }

  private prepareEntry(binding: Binding, input: unknown): Attempt {
    const value = object(input, ['requestId', 'selectionId', 'configId', 'text', 'budget', 'sourceMessageIds']);
    identifier(value.requestId); identifier(value.selectionId); identifier(value.configId);
    const request = value as unknown as GenerationPrepareInput;
    const selected = binding.selection.current();
    if (!selected || selected.context.confirmationScope !== request.selectionId) fail('GENERATION_SELECTION_CHANGED');
    const profile = this.#profiles.get(request.configId);
    if (!profile) fail('GENERATION_CONFIG_UNTRUSTED');
    const fingerprint = canonicalLifecycleJson(input);
    let entry = this.#attempts.get(request.requestId);
    if (entry && entry.fingerprint !== fingerprint) fail('GENERATION_REQUEST_CHANGED');
    if (!entry) {
      if (this.#attempts.size >= 256) fail('GENERATION_CAPACITY');
      const model = profile.record.model_profile;
      entry = { fingerprint, configId: request.configId, request: freezeLifecycle({ instance_id: binding.instanceId,
        session_id: selected.context.sessionId, idempotency_key: request.requestId,
        confirmation_scope: selected.context.confirmationScope, request: { text: request.text, execution_mode: 'controlled_local',
          model: { provider_id: model.provider_id, model_id: model.model_id, api_profile: model.api_profile,
            configuration_ref: request.configId }, budget: structuredClone(request.budget),
          source_message_ids: structuredClone(request.sourceMessageIds) } }) };
      new GenerationCodec().validate('PrepareRequest', entry.request);
      this.#attempts.set(request.requestId, entry);
    }
    return entry;
  }

  private async prepared(binding: Binding, entry: Attempt): Promise<GenerationAttemptView> {
    if (entry.result) return entry.result;
    if (entry.failureCode) fail(entry.failureCode);
    const item = await binding.agent.prepare(entry.configId, entry.request);
    return entry.result = freezeLifecycle({ requestId: entry.request.idempotency_key, handle: item.handle,
      workspaceId: item.summary.workspace_id, sessionId: item.summary.session_id, outcome: 'prepared', status: item.summary.status });
  }

  private async send(binding: Binding, input: unknown): Promise<GenerationAttemptView> {
    const entry = this.prepareEntry(binding, input);
    if (entry.sendAttempted) {
      if (entry.result) return entry.result;
      return fail(entry.failureCode ?? 'GENERATION_RESOLVE_REQUIRED');
    }
    entry.sendAttempted = true;
    try {
      const prepared = await this.prepared(binding, entry);
      const result = await binding.agent.start(prepared.handle);
      return entry.result = freezeLifecycle({ ...prepared, outcome: result.outcome,
        status: result.outcome === 'observed' ? result.status : prepared.status });
    } catch (error) {
      entry.failureCode = error instanceof GenerationError ? error.code : 'GENERATION_REQUEST_FAILED';
      if (entry.result) entry.result = freezeLifecycle({ ...entry.result, outcome: 'unknown' });
      throw error;
    }
  }
}
