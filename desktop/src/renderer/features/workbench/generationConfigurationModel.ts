import type { GenerationModelSelection, GenerationProfileInspection, GenerationProfileMutationView, GenerationProfileProposal,
  GenerationProfileView, NativeGenerationBridge, NativeGenerationState } from '../../../shared/nativeGeneration.js';

type Bridge = Pick<NativeGenerationBridge, 'getGenerationState' | 'inspectGenerationProfile' | 'registerGenerationProfile' | 'resolveGenerationProfile'>;
type Target = GenerationProfileInspection['proposal'];
interface ModelSettings {
  readonly selectedProviderId: string;
  readonly modelName: string;
  readonly providers: readonly {
    readonly id: string; readonly enabled: boolean; readonly models: readonly string[];
    readonly providerType?: string; readonly protocol: string; readonly baseUrl: string;
    readonly credentialRef?: string; readonly credentialEnv: string;
  }[];
}
export interface GenerationConfigurationState {
  readonly busy: boolean;
  readonly phase: 'idle' | 'unavailable' | 'checking' | 'ready' | 'unknown' | 'rejected';
  readonly code: string | null;
  readonly profile: GenerationProfileView | null;
  readonly mutation: GenerationProfileMutationView | null;
}
interface Attempt { readonly request: GenerationProfileProposal; result: GenerationProfileMutationView | null }
class ConfigurationError extends Error {
  readonly code: string;
  constructor(code: string) { super(code); this.code = code; }
}
function fail(code: string): never { throw new ConfigurationError(code); }
function same(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (!left || !right || typeof left !== 'object' || typeof right !== 'object' || Array.isArray(left) !== Array.isArray(right)) return false;
  const a = Object.keys(left).sort(), b = Object.keys(right).sort();
  return a.length === b.length && a.every((key, index) => key === b[index]
    && same((left as Record<string, unknown>)[key], (right as Record<string, unknown>)[key]));
}

/** Presets are presentation metadata. Only explicitly supported runtime families can form a proposal. */
export function selectedGenerationModel(settings: ModelSettings,
  options: { readonly thinking: boolean; readonly streaming: boolean }): GenerationModelSelection {
  const selected = settings.providers.filter((item) => item.id === settings.selectedProviderId);
  if (selected.length !== 1 || !selected[0]!.enabled || !settings.modelName
    || !selected[0]!.models.includes(settings.modelName)) fail('GENERATION_MODEL_NOT_SELECTED');
  const provider = selected[0]!;
  const family = provider.providerType;
  if (!['openai', 'deepseek'].includes(family as string) || provider.protocol !== 'openai-compatible') fail('GENERATION_PROVIDER_UNSUPPORTED');
  if (typeof options.thinking !== 'boolean' || typeof options.streaming !== 'boolean') fail('GENERATION_MODEL_OPTIONS_REQUIRED');
  if (Boolean(provider.credentialRef) === Boolean(provider.credentialEnv)) fail('GENERATION_CREDENTIAL_SOURCE_REQUIRED');
  return Object.freeze({ providerConfigId: provider.id, providerId: family as 'openai' | 'deepseek', endpoint: provider.baseUrl,
    modelId: settings.modelName, credential: Object.freeze(provider.credentialRef
      ? { kind: 'vault' as const, reference: provider.credentialRef, protocol: 'openai-compatible' as const, baseUrl: provider.baseUrl }
      : { kind: 'environment' as const, name: provider.credentialEnv }), ...options });
}

/** Configuration is non-secret metadata. This owner has no prepare/start, credential or probe method. */
export class GenerationConfigurationModel {
  readonly #bridge: Bridge;
  readonly #newKey: () => string;
  readonly #listeners = new Set<() => void>();
  readonly #attempts = new Map<string, Attempt>();
  #selected: GenerationModelSelection | null = null;
  #available = false;
  #revision = 0;
  #busy = false;
  #target: Target | null = null;
  #state: GenerationConfigurationState = Object.freeze({ busy: false, phase: 'unavailable', code: null, profile: null, mutation: null });
  constructor(bridge: Bridge, newKey: () => string = () => crypto.randomUUID()) { this.#bridge = bridge; this.#newKey = newKey; }
  subscribe = (listener: () => void): (() => void) => { this.#listeners.add(listener); return () => { this.#listeners.delete(listener); }; };
  snapshot = (): GenerationConfigurationState => this.#state;

  select(input: GenerationModelSelection | null, available: boolean): void {
    if (same(input, this.#selected) && available === this.#available) return;
    this.#revision++;
    this.#selected = input ? structuredClone(input) : null;
    this.#available = available; this.#target = null;
    this.publish({ phase: input && available ? 'idle' : 'unavailable', code: null, profile: null, mutation: null });
  }
  invalidate(): void { this.#revision++; this.#available = false; this.#target = null;
    this.publish({ phase: 'unavailable', code: null, profile: null, mutation: null }); }

  /** Called for the selected model before Send; no Run request or hidden budget is constructed here. */
  async synchronize(): Promise<void> {
    if (this.#busy || !this.#available || !this.#selected) return;
    const input = structuredClone(this.#selected), revision = this.#revision;
    await this.operation(revision, async () => {
      const inspected = await this.inspect(input, revision);
      const target = this.#target = inspected.proposal;
      const history = await this.history(revision);
      const unknown = history.mutations.find((item) => item.configId === target.configId && item.outcome === 'unknown');
      const local = this.#attempts.get(target.configId);
      if (unknown || (local && (!local.result || local.result.outcome === 'unknown'))) {
        if (unknown && local) local.result = unknown;
        this.publish({ phase: 'unknown', code: 'GENERATION_PROFILE_RESOLVE_REQUIRED', profile: null, mutation: unknown ?? local!.result }); return;
      }
      const known = this.match(inspected, history);
      if (known) { this.publish({ phase: 'ready', code: null, profile: known, mutation: null }); return; }
      if (inspected.current?.status === 'revoked') fail('GENERATION_PROFILE_REVOKED');
      if (this.#attempts.size >= 256 && !local) fail('GENERATION_CAPACITY');
      const request = Object.freeze({ ...target, requestId: this.#newKey(), expectedVersion: inspected.current?.profile_version ?? null });
      const attempt: Attempt = { request, result: null };
      this.#attempts.set(target.configId, attempt);
      const response = await this.#bridge.registerGenerationProfile(request);
      // Keep the original attempt even when selection changes or the IPC response is lost.
      if (!response.ok) { this.current(revision); this.publish({ phase: 'unknown', code: response.code, profile: null, mutation: null }); return; }
      this.correlate(response.value, request);
      attempt.result = response.value;
      this.current(revision);
      await this.accept(response.value, target, input, revision);
    });
  }

  /** Query the original mutation only. A missing local acknowledgement never permits a new POST. */
  async resolve(): Promise<void> {
    if (this.#busy || !this.#available || !this.#selected || !this.#target) return;
    const input = structuredClone(this.#selected), target = this.#target, revision = this.#revision;
    await this.operation(revision, async () => {
      const history = await this.history(revision), local = this.#attempts.get(target.configId);
      const retained = local ? history.mutations.find((item) => item.requestId === local.request.requestId && item.configId === target.configId)
        : history.mutations.find((item) => item.configId === target.configId && item.outcome === 'unknown');
      const mutation = retained ?? local?.result ?? this.#state.mutation;
      if (!mutation || mutation.configId !== target.configId) fail('GENERATION_PROFILE_RESOLVE_REQUIRED');
      let result = mutation;
      if (mutation.outcome === 'unknown') {
        const response = await this.#bridge.resolveGenerationProfile(mutation.handle);
        this.current(revision);
        if (!response.ok) fail(response.code);
        result = response.value;
        if (result.handle !== mutation.handle || result.requestId !== mutation.requestId || result.configId !== mutation.configId) fail('GENERATION_EVIDENCE_MISMATCH');
      }
      if (local) { this.correlate(result, local.request); local.result = result; }
      await this.accept(result, target, input, revision);
    });
  }

  private async accept(result: GenerationProfileMutationView, target: Target, input: GenerationModelSelection, revision: number): Promise<void> {
    if (result.outcome !== 'observed') {
      this.publish({ phase: result.outcome, code: result.code, profile: null, mutation: result }); return;
    }
    const inspected = await this.inspect(input, revision), history = await this.history(revision);
    if (!same(inspected.proposal, target)) fail('GENERATION_EVIDENCE_MISMATCH');
    const profile = this.match(inspected, history);
    if (!profile) fail('GENERATION_PROFILE_CHANGED');
    this.publish({ phase: 'ready', code: null, profile, mutation: result });
  }
  private match(inspected: GenerationProfileInspection, history: NativeGenerationState): GenerationProfileView | null {
    const target = inspected.proposal, current = inspected.current;
    if (!current || current.status !== 'current') return null;
    const profile = history.profiles.find((item) => item.record.proposal.config_id === target.configId);
    const p = current.proposal;
    return profile && same(profile.record, current) && same(profile.credential, target.credential)
      && p.provider_id === target.providerId && p.endpoint === target.endpoint && p.model_id === target.modelId
      && p.thinking === target.thinking && p.streaming === target.streaming ? profile : null;
  }
  private async inspect(input: GenerationModelSelection, revision: number): Promise<GenerationProfileInspection> {
    const response = await this.#bridge.inspectGenerationProfile(input); this.current(revision);
    if (!response.ok) fail(response.code);
    const value = response.value, p = value.proposal;
    if (value.selectionMode !== 'current_on_prepare') fail('GENERATION_PROFILE_NOT_ACTIVE');
    if (p.providerId !== input.providerId || p.modelId !== input.modelId || p.thinking !== input.thinking || p.streaming !== input.streaming
      || (value.current && value.current.proposal.config_id !== p.configId)) fail('GENERATION_EVIDENCE_MISMATCH');
    return value;
  }
  private async history(revision: number): Promise<NativeGenerationState> {
    const response = await this.#bridge.getGenerationState(); this.current(revision);
    if (!response.ok) fail(response.code);
    return response.value;
  }
  private correlate(value: GenerationProfileMutationView, request: GenerationProfileProposal): void {
    if (value.requestId !== request.requestId || value.configId !== request.configId) fail('GENERATION_EVIDENCE_MISMATCH');
  }
  private current(revision: number): void { if (revision !== this.#revision || !this.#available) fail('GENERATION_SELECTION_CHANGED'); }
  private async operation(revision: number, work: () => Promise<void>): Promise<void> {
    this.#busy = true; this.publish({ ...this.#state, phase: 'checking', code: null, profile: null });
    try { await work(); }
    catch (error) {
      if (revision === this.#revision) {
        const attempt = this.#target ? this.#attempts.get(this.#target.configId) : undefined;
        const unresolved = (attempt && (!attempt.result || attempt.result.outcome === 'unknown'))
          || this.#state.mutation?.outcome === 'unknown';
        this.publish({ ...this.#state, phase: unresolved ? 'unknown' : 'rejected', profile: null,
          code: error instanceof ConfigurationError ? error.code : 'GENERATION_CHANNEL_UNAVAILABLE' });
      }
    } finally { this.#busy = false; this.publish(this.#state); }
  }
  private publish(value: Omit<GenerationConfigurationState, 'busy'>): void {
    this.#state = Object.freeze({ ...value, busy: this.#busy });
    for (const listener of this.#listeners) listener();
  }
}
