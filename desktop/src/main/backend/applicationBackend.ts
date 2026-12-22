import { createHash, randomUUID } from 'node:crypto';
import { lstat, mkdir, readFile, realpath } from 'node:fs/promises';
import { isAbsolute, join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { decodeContractJson } from './contractJson.js';
import { LifecycleError, freezeLifecycle, type Readiness, type ShutdownStatus } from './lifecycleCodec.js';
import type { DesktopLifecycleClient } from './lifecycleClient.js';
import { BACKEND_AGENT_CAPABILITIES, BackendPythonProbeError, OwnedBackend, type BackendStartupMode } from './ownedBackend.js';
import type { BackendLifecycleState } from '../../shared/backendLifecycle.js';
import type { ProjectionPage, ProjectionReadRequest } from '../../shared/projectionContent.js';
import type { BackendHttpTransport } from './httpTransport.js';
import type { DesktopGenerationClient } from './generationClient.js';
import type { DesktopProfilesClient } from './profileClient.js';
import type { LocalIndexClient } from './localIndexClient.js';
import type { WorkspaceValidationClient } from './workspaceValidationClient.js';
import { MEMORY_CANDIDATES_CAPABILITY } from './memoryCandidates.js';
import type { MemoryCandidateResult } from '../../shared/memoryCandidates.js';
import { LogicalDesktopAgent, NativeDesktopAgent } from './nativeDesktopAgent.js';
import type { NativeGenerationOptions } from './generationBroker.js';
import type { LogicalPrepareRequest, LogicalPreparedGeneration } from './generationCodec.js';
import type { GenerationIpcBackend } from './generationIpc.js';
import type { GenerationProfileJournalPort } from './generationProfileJournal.js';
import type { RunSnapshotView } from '../../shared/runProjection.js';

/** Main-only installed backend. All paths come from Electron's trusted application/profile layout. */
export class ApplicationBackend {
  readonly #installation: string;
  readonly #data: string;
  readonly #waitMs: number;
  readonly #mode: BackendStartupMode;
  #start: Promise<void> | undefined;
  #child: OwnedBackend | undefined;
  #client: DesktopLifecycleClient | undefined;
  #status: BackendLifecycleState = freezeLifecycle({ phase: 'unavailable', health: null, capabilities: [], code: null, backendExit: null, shutdown: null, startupElapsedMs: null });
  #refresh: Promise<BackendLifecycleState> | undefined;
  #lastRefresh = 0;
  #stop: Promise<boolean> | undefined;
  #requestId: string | undefined;
  #safe = false;
  #launchUnverified = false;
  #startupBeganAt: number | undefined;
  #agent: NativeDesktopAgent | LogicalDesktopAgent | undefined;
  #logicalGeneration: GenerationIpcBackend<LogicalPrepareRequest, LogicalPreparedGeneration> | undefined;

  constructor(installation: string, dataDirectory: string,
    options: { shutdownWaitMs?: number; mode?: BackendStartupMode } = {}) {
    if (!isAbsolute(installation) || !isAbsolute(dataDirectory)) throw new Error('Invalid application backend paths');
    this.#installation = installation;
    this.#data = dataDirectory;
    this.#waitMs = options.shutdownWaitMs ?? 15_000;
    this.#mode = options.mode ?? 'metadata';
    if (!['metadata', 'readonly_agent', 'logical_agent', 'logical_tools_agent', 'compaction_agent'].includes(this.#mode)) throw new Error('Invalid backend startup mode');
    if (!Number.isSafeInteger(this.#waitMs) || this.#waitMs < 1 || this.#waitMs > 60_000) throw new Error('Invalid shutdown deadline');
  }

  get state(): BackendLifecycleState { return this.#status; }

  localIndexClient(): LocalIndexClient | undefined {
    if (!this.#client || this.#status.phase !== 'ready' || this.#requestId || this.#child?.state.rootExit
      || !this.#status.capabilities.includes('local-index.v1')) return undefined;
    return this.#client.createLocalIndexClient();
  }

  workspaceValidationClient(): WorkspaceValidationClient | undefined {
    if (!this.#client || this.#status.phase !== 'ready' || this.#requestId || this.#child?.state.rootExit
      || !this.#status.capabilities.includes('workspace-validation.v1')) return undefined;
    return this.#client.createWorkspaceValidationClient();
  }

  skillSourcesTransport(): BackendHttpTransport | undefined {
    if (!this.#client || this.#status.phase !== 'ready' || this.#requestId || this.#child?.state.rootExit
      || !this.#status.capabilities.includes('skill-sources.v1')) return undefined;
    return this.#client.createBackendTransport();
  }

  async manageMemoryCandidates(request: unknown, signal: AbortSignal): Promise<MemoryCandidateResult> {
    if (!this.#client || this.#status.phase !== 'ready' || this.#requestId || this.#child?.state.rootExit
      || !this.#status.capabilities.includes(MEMORY_CANDIDATES_CAPABILITY)) return { ok: false, code: 'MEMORY_UNAVAILABLE' };
    return this.#client.manageMemoryCandidates(request, signal);
  }

  profilesClient(): DesktopProfilesClient | undefined {
    if (!this.agentAvailable('readonly_agent')) return undefined;
    return this.#client!.createProfilesClient();
  }

  generationClient(): DesktopGenerationClient | undefined {
    if (!this.agentAvailable('readonly_agent')) return undefined;
    return this.#client!.createGenerationClient();
  }

  async generationReadiness(signal: AbortSignal): Promise<Readiness> {
    if (!this.agentAvailable('readonly_agent')) throw new LifecycleError('GENERATION_UNAVAILABLE');
    return this.#client!.readiness(signal);
  }

  /** Trusted main supplies document selection and credential access; renderer cannot construct this composition. */
  createNativeAgent(options: Pick<NativeGenerationOptions, 'context' | 'showMessageBox' | 'readCredential' | 'resolveCredential' | 'beforeCredential' | 'now'>
    & { readonly profileJournal?: GenerationProfileJournalPort }): NativeDesktopAgent {
    if (!this.agentAvailable('readonly_agent')) throw new LifecycleError('GENERATION_UNAVAILABLE');
    if (this.#agent) throw new LifecycleError('GENERATION_BINDING_EXISTS');
    this.#agent = new NativeDesktopAgent(this.profilesClient()!, this.generationClient()!, {
      ...options,
      readiness: (signal) => this.generationReadiness(signal),
      observeRun: async (runId, signal) => {
        const transport = this.observationTransport();
        if (!transport) throw new LifecycleError('GENERATION_UNAVAILABLE');
        return (await transport.request({ operation: 'getRun', id: runId }, { signal })).body as RunSnapshotView;
      },
    });
    return this.#agent;
  }

  /** Stable main-only composition; a legacy capability or restored journal cannot select this mode. */
  logicalGenerationBackend(): GenerationIpcBackend<LogicalPrepareRequest, LogicalPreparedGeneration> | undefined {
    if (!this.agentAvailable('logical_agent')) return undefined;
    const compaction = this.#mode === 'compaction_agent';
    const combined = this.#mode === 'logical_tools_agent';
    const profiles = () => compaction ? this.#client!.createCompactionProfilesClient()
      : combined ? this.#client!.createCombinedProfilesClient() : this.#client!.createLogicalProfilesClient();
    this.#logicalGeneration ??= Object.freeze<GenerationIpcBackend<LogicalPrepareRequest, LogicalPreparedGeneration>>({
      profileProtocol: compaction ? 'desktop-profiles.v4' : combined ? 'desktop-profiles.v3' : 'desktop-profiles.v2',
      profilesClient: () => this.agentAvailable('logical_agent') ? profiles() : undefined,
      generationClient: () => this.agentAvailable('logical_agent') ? this.#client!.createLogicalGenerationClient() : undefined,
      workbenchTransport: (write: boolean) => this.workbenchTransport(write),
      createNativeAgent: (options) => {
        if (!this.agentAvailable('logical_agent')) throw new LifecycleError('GENERATION_UNAVAILABLE');
        if (this.#agent) throw new LifecycleError('GENERATION_BINDING_EXISTS');
        const agent = new LogicalDesktopAgent(profiles(), this.#client!.createLogicalGenerationClient(), {
          ...options,
          readiness: (signal) => {
            if (!this.agentAvailable('logical_agent')) throw new LifecycleError('GENERATION_UNAVAILABLE');
            return this.#client!.readiness(signal);
          },
          observeRun: async (runId, signal) => {
            const transport = this.logicalObservationTransport();
            if (!transport) throw new LifecycleError('GENERATION_UNAVAILABLE');
            return (await transport.request({ operation: 'getRun', id: runId }, { signal })).body as RunSnapshotView;
          },
        }, compaction ? 'desktop-profiles.v4' : combined);
        this.#agent = agent;
        return agent;
      },
    });
    return this.#logicalGeneration;
  }

  private agentAvailable(mode: Exclude<BackendStartupMode, 'metadata'>): boolean {
    const selected = mode === 'logical_agent' && (this.#mode === 'logical_tools_agent' || this.#mode === 'compaction_agent') ? this.#mode : mode;
    return this.#mode === selected && !!this.#client && this.#status.phase === 'ready'
      && !this.#requestId && !this.#child?.state.rootExit
      && BACKEND_AGENT_CAPABILITIES[selected].every((capability) => this.#status.capabilities.includes(capability));
  }

  logicalObservationTransport(): BackendHttpTransport | undefined {
    if (!this.#client || this.#status.phase !== 'ready' || this.#requestId || this.#child?.state.rootExit
      || !['logical-observation.v1', 'logical-observation.v2'].some((capability) => this.#status.capabilities.includes(capability))) return undefined;
    return this.#client.createLogicalObservationTransport();
  }

  /** Main-only negotiated read capability, available after actual startup readiness. */
  observationTransport(): BackendHttpTransport | undefined {
    if (!this.#client || this.#status.phase !== 'ready' || this.#requestId || this.#child?.state.rootExit
      || !this.#status.capabilities.includes('run.observe')) return undefined;
    return this.#client.createBackendTransport();
  }

  workbenchTransport(write: boolean): BackendHttpTransport | undefined {
    if (!this.#client || this.#status.phase !== 'ready' || this.#requestId || this.#child?.state.rootExit
      || !this.#status.capabilities.includes(write ? 'workbench.create' : 'workbench.read')) return undefined;
    return this.#client.createBackendTransport();
  }

  artifactTransport(): BackendHttpTransport | undefined {
    if (!this.#status.capabilities.includes('artifacts.read')) return undefined;
    return this.observationTransport();
  }

  validationTransport(): BackendHttpTransport | undefined {
    if (!this.#status.capabilities.includes('validation.read')) return undefined;
    return this.observationTransport();
  }

  /** Existing controls, including emergency cancellation, do not grant execution admission. */
  controlTransport(): BackendHttpTransport | undefined {
    if (!this.#client || !['ready', 'reconciling'].includes(this.#status.phase) || this.#requestId || this.#child?.state.rootExit
      || !this.#status.capabilities.includes('run.control')) return undefined;
    return this.#status.capabilities.includes('logical-observation.v2')
      ? this.#client.createLogicalObservationTransport() : this.#client.createBackendTransport();
  }

  async controlReadiness(signal: AbortSignal): Promise<Readiness> {
    if (!this.controlTransport()) throw new LifecycleError('CONTROL_UNAVAILABLE');
    return this.#client!.readiness(signal);
  }

  async readProjection(request: ProjectionReadRequest, signal: AbortSignal): Promise<ProjectionPage> {
    if (!this.#client || this.#requestId || this.#child?.state.rootExit
      || !this.#status.capabilities.includes('projection.read')) throw new LifecycleError('PROJECTION_UNAVAILABLE');
    return this.#client.readProjection(request, signal);
  }

  start(): Promise<void> {
    this.#start ??= this.launch();
    return this.#start;
  }

  /** Coalesced read-only status. Renderer calls cannot select a port, token, path or backend. */
  async status(): Promise<BackendLifecycleState> {
    if (this.#refresh) return this.#refresh;
    if (!this.#client || !['ready', 'reconciling'].includes(this.#status.phase)
      || Date.now() - this.#lastRefresh < 1000) return this.#status;
    this.#lastRefresh = Date.now();
    this.#refresh = this.readReadiness().finally(() => { this.#refresh = undefined; });
    return this.#refresh;
  }

  /** Call only after native user confirmation. Retrying preserves the original shutdown intent. */
  cancelAndExit(): Promise<boolean> {
    this.#stop ??= this.stop().finally(() => { this.#stop = undefined; });
    return this.#stop;
  }

  private update(changes: Partial<BackendLifecycleState>): void {
    this.#status = freezeLifecycle({ ...this.#status, ...changes });
  }

  private async launch(): Promise<void> {
    this.#startupBeganAt = performance.now();
    this.update({ phase: 'starting' });
    try {
      const info = await lstat(this.#installation).catch((error: NodeJS.ErrnoException) => {
        if (error.code === 'ENOENT') return null;
        throw error;
      });
      if (!info) { this.update({ phase: 'unavailable', code: 'BACKEND_NOT_INSTALLED' }); return; }
      if (!info.isDirectory() || info.isSymbolicLink()) throw new LifecycleError('BACKEND_INSTALLATION_INVALID');
      const manifestPath = join(this.#installation, 'build.json');
      const manifestInfo = await lstat(manifestPath);
      if (!manifestInfo.isFile() || manifestInfo.isSymbolicLink() || manifestInfo.size > 16384) throw new LifecycleError('BACKEND_INSTALLATION_INVALID');
      const manifest = decodeContractJson(await readFile(manifestPath, 'utf8')) as Record<string, unknown>;
      if (!manifest || manifest.owner !== 'devflow-desktop-runtime' || manifest.format !== 1 || manifest.platform !== process.platform
        || typeof manifest.python_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(manifest.python_sha256)) {
        throw new LifecycleError('BACKEND_INSTALLATION_INVALID');
      }
      const executable = join(this.#installation, 'python', 'python.exe');
      if (createHash('sha256').update(await readFile(executable)).digest('hex') !== manifest.python_sha256) {
        throw new LifecycleError('BACKEND_INSTALLATION_INVALID');
      }
      await mkdir(this.#data, { recursive: true });
      const result = await OwnedBackend.launch({ kind: 'python', executable,
        applicationDirectory: join(this.#installation, 'application'), dataDirectory: await realpath(this.#data), mode: this.#mode }, {
        protocolVersion: 2,
        supportedVersions: { api: [2], event: [2], hitl: [1], question: [1], tools: [2], graph: [1] },
        requiredCapabilities: ['desktop.lifecycle', 'projection.read', 'desktop.owner_watch',
          ...BACKEND_AGENT_CAPABILITIES[this.#mode]],
      });
      this.#child = result.backend;
      if (!result.ok) {
        this.#launchUnverified = result.cleanup !== 'root_exit_observed';
        const exit = result.backend.state.rootExit;
        this.update({ phase: 'failed', code: result.code, backendExit: exit?.observation === 'exit'
          ? { observation: 'original_process_exited', instanceId: null, code: exit.code, signal: exit.signal, runtimeSafety: 'unverified' } : null });
        return;
      }
      this.#client = result.backend.connection;
      this.update({ capabilities: this.#client.listening.capabilities, phase: 'reconciling' });
      result.backend.subscribe((state) => {
        if (state.rootExit) {
          this.#agent?.close();
          this.update({ phase: this.#safe && state.rootExit.code === 0 ? 'stopped' : 'failed',
          code: this.#safe && state.rootExit.code === 0 ? null : 'BACKEND_EXIT_UNVERIFIED',
          backendExit: { observation: 'original_process_exited', instanceId: this.#client!.listening.instance_id,
            code: state.rootExit.code, signal: state.rootExit.signal, runtimeSafety: 'unverified' } });
        }
      });
      await this.readReadiness();
    } catch (error) {
      this.#launchUnverified = error instanceof BackendPythonProbeError && error.rootExit === null;
      this.update({ phase: 'failed', code: error instanceof LifecycleError ? error.code : 'BACKEND_STARTUP_FAILED' });
    }
  }

  private async readReadiness(): Promise<BackendLifecycleState> {
    try {
      const ready = await this.#client!.readiness();
      if (!this.#requestId && !this.#child?.state.rootExit) {
        const phase = ready.phase === 'ready' ? 'ready' : 'reconciling';
        this.update({ phase, health: ready.health, code: ready.reason_code,
          ...(phase === 'ready' && this.#startupBeganAt !== undefined && this.#status.startupElapsedMs === null
            ? { startupElapsedMs: Math.max(0, Math.round(performance.now() - this.#startupBeganAt)) } : {}) });
      }
    } catch (error) {
      if (!this.#requestId && !this.#child?.state.rootExit) this.update({ phase: 'reconciling', code: error instanceof LifecycleError ? error.code : 'BACKEND_STATUS_UNAVAILABLE' });
    }
    return this.#status;
  }

  private evidence(status: ShutdownStatus): void {
    this.#safe = status.safe_to_exit;
    this.update({ phase: 'stopping', code: null, shutdown: { activeRuns: status.active_runs.length,
      pendingDrain: Object.entries(status.drain).filter(([, complete]) => !complete).map(([name]) => name) } });
  }

  private async stop(): Promise<boolean> {
    await this.#start;
    if (this.#launchUnverified) {
      if (!this.#child || !await this.#child.waitForExit(this.#waitMs)) return false;
      this.#launchUnverified = false;
    }
    if (!this.#client || !this.#child) return true;
    this.#requestId ??= `shutdown_${randomUUID()}`;
    this.#agent?.close();
    const signal = AbortSignal.timeout(this.#waitMs);
    const deadline = Date.now() + this.#waitMs;
    this.update({ phase: 'stopping', code: null });
    try {
      if (!this.#safe) {
        // Each explicit retry repeats only this intent; runtime can retry a failed drain.
        this.evidence(await this.#client.requestShutdown(this.#requestId, signal));
        while (!this.#safe) {
          await delay(250, undefined, { signal });
          this.evidence(await this.#client.shutdownStatus(signal));
        }
      }
      const exit = await this.#child.waitForExit(Math.max(1, deadline - Date.now()), signal);
      if (!exit || exit.code !== 0 || exit.signal !== null) throw new LifecycleError('BACKEND_EXIT_UNVERIFIED');
      this.#client.close();
      this.#child.disposeAfterExit();
      this.update({ phase: 'stopped', code: null });
      return true;
    } catch (error) {
      this.update({ code: signal.aborted ? 'SHUTDOWN_WAIT_TIMEOUT' : error instanceof LifecycleError ? error.code : 'SHUTDOWN_UNVERIFIED' });
      return false;
    }
  }
}
