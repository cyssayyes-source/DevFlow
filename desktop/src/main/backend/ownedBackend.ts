import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { realpath, stat } from 'node:fs/promises';
import { isAbsolute } from 'node:path';
import { Duplex } from 'node:stream';
import { DesktopLifecycleClient, type LifecycleClientOptions } from './lifecycleClient.js';
import { DesktopLifecycleCodec, LifecycleError, freezeLifecycle, type SupportedVersions } from './lifecycleCodec.js';
import { decodeContractJson } from './contractJson.js';
import { StartupHandshake } from './lifecycleHandshake.js';
import { AUTOMATIC_HISTORY_CAPABILITY } from './generationCodec.js';

export type BackendStartupMode = 'metadata' | 'readonly_agent' | 'logical_agent' | 'logical_tools_agent' | 'compaction_agent';
export const BACKEND_AGENT_CAPABILITIES = Object.freeze({
  metadata: Object.freeze([] as string[]),
  readonly_agent: Object.freeze(['desktop-profiles.v1', 'desktop-generation.v1']),
  logical_agent: Object.freeze(['desktop-profiles.v2', 'desktop-generation.v2', AUTOMATIC_HISTORY_CAPABILITY, 'logical-observation.v1', 'run.control']),
  compaction_agent: Object.freeze(['desktop-profiles.v4', 'desktop-generation.v2', AUTOMATIC_HISTORY_CAPABILITY, 'logical-observation.v2', 'run.control']),
  logical_tools_agent: Object.freeze(['desktop-profiles.v3', 'desktop-generation.v2', AUTOMATIC_HISTORY_CAPABILITY, 'logical-observation.v2', 'run.control']),
});

export interface TrustedBackendTarget {
  readonly kind: 'python' | 'packaged';
  readonly executable: string;
  readonly applicationDirectory: string;
  readonly dataDirectory: string;
  readonly mode?: BackendStartupMode;
}

export interface BackendNegotiation {
  readonly protocolVersion?: 1 | 2;
  readonly supportedVersions: SupportedVersions;
  readonly requiredCapabilities: readonly string[];
}

export interface BackendLaunchOptions extends LifecycleClientOptions {
  readonly signal?: AbortSignal;
  readonly startupTimeoutMs?: number;
  readonly cleanupTimeoutMs?: number;
  readonly probeTimeoutMs?: number;
  readonly stderrByteLimit?: number;
}

export interface BackendRootExit {
  readonly observation: 'exit' | 'spawn_failed';
  readonly code: number | null;
  readonly signal: NodeJS.Signals | null;
  readonly scope: 'backend_process_only';
  readonly runtimeSafety: 'unverified';
}

export interface OwnedBackendState {
  readonly phase: 'starting' | 'listening' | 'startup_failed' | 'exited';
  readonly startupError: string | null;
  readonly processError: string | null;
  readonly rootExit: BackendRootExit | null;
  readonly stderr: { readonly countedBytes: number; readonly limitReached: boolean };
}

export type BackendLaunchResult = { readonly ok: true; readonly backend: OwnedBackend }
  | { readonly ok: false; readonly backend: OwnedBackend; readonly code: string;
    readonly cleanup: 'root_exit_observed' | 'root_exit_unverified' };

interface LaunchPlan {
  readonly kind: TrustedBackendTarget['kind'];
  readonly mode: BackendStartupMode;
  readonly executable: string;
  readonly arguments: readonly string[];
  readonly cwd: string;
  readonly identity: { readonly device: string; readonly inode: string };
}

const environmentNames = new Set(['systemroot', 'windir', 'comspec', 'temp', 'tmp', 'userprofile', 'localappdata',
  'appdata', 'programdata', 'homedrive', 'homepath', 'path', 'lang', 'lc_all']);

function environment(): NodeJS.ProcessEnv {
  // Backend credentials use the trusted configuration/resolver; Python/Node startup injection is not inherited.
  const values: NodeJS.ProcessEnv = {};
  for (const name of Object.keys(process.env)) {
    if (!environmentNames.has(name.toLowerCase())) continue;
    const value = process.env[name];
    if (value !== undefined && !value.includes('\0')) values[name] = value;
  }
  values.PYTHONNOUSERSITE = '1';
  values.PYTHONDONTWRITEBYTECODE = '1';
  const selection = process.env.DEVFLOW_CONTEXT_SELECTION;
  if (selection && ['legacy', 'shadow', 'active'].includes(selection)) values.DEVFLOW_CONTEXT_SELECTION = selection;
  if (process.env.DEVFLOW_MEMORY_RECALL === '1') values.DEVFLOW_MEMORY_RECALL = '1';
  if (process.env.DEVFLOW_WORKSPACE_SNAPSHOT === '1') values.DEVFLOW_WORKSPACE_SNAPSHOT = '1';
  return values;
}

/** Resolve a target already selected by main's trusted install/data-directory configuration. */
export async function resolveTrustedBackendTarget(target: TrustedBackendTarget): Promise<LaunchPlan> {
  if (!target || typeof target !== 'object' || Object.getPrototypeOf(target) !== Object.prototype
    || Reflect.ownKeys(target).length !== (Object.hasOwn(target, 'mode') ? 5 : 4)
    || Object.values(Object.getOwnPropertyDescriptors(target)).some(
      (field) => !('value' in field) || !field.enumerable)
    || (Object.hasOwn(target, 'mode') && !['metadata', 'readonly_agent', 'logical_agent', 'logical_tools_agent', 'compaction_agent'].includes(target.mode!))
    || !['python', 'packaged'].includes(target.kind)
    || [target.executable, target.applicationDirectory, target.dataDirectory].some((value) =>
      typeof value !== 'string' || value.length > 32768 || value.includes('\0') || !isAbsolute(value))) {
    throw new LifecycleError('BACKEND_TARGET_INVALID');
  }
  const selected = { ...target };
  try {
    const [executable, cwd, directory] = await Promise.all([
      realpath(selected.executable), realpath(selected.applicationDirectory), realpath(selected.dataDirectory),
    ]);
    const [program, application, data] = await Promise.all([stat(executable, { bigint: true }), stat(cwd), stat(directory)]);
    if (!program.isFile() || !application.isDirectory() || !data.isDirectory()) throw new Error();
    const arguments_ = selected.kind === 'python' ? ['-m', 'devflow', '--desktop', '--data-dir', directory]
      : ['--desktop', '--data-dir', directory];
    if (selected.mode === 'readonly_agent') arguments_.push('--desktop-readonly-agent');
    if (selected.mode === 'logical_agent') arguments_.push('--desktop-logical-agent');
    if (selected.mode === 'compaction_agent') arguments_.push('--desktop-compaction-agent');
    if (selected.mode === 'logical_tools_agent') arguments_.push('--desktop-logical-tools-agent');
    return freezeLifecycle({ kind: selected.kind, mode: selected.mode ?? 'metadata', executable, arguments: arguments_, cwd,
      identity: { device: program.dev.toString(), inode: program.ino.toString() } });
  } catch { throw new LifecycleError('BACKEND_TARGET_UNAVAILABLE'); }
}

function milliseconds(value: number | undefined, fallback: number, maximum: number): number {
  const result = value ?? fallback;
  if (!Number.isSafeInteger(result) || result < 1 || result > maximum) throw new RangeError('Invalid backend launch limits');
  return result;
}

const PYTHON_IDENTITY_SCRIPT = 'import json,sys; print(json.dumps({"executable":sys.executable,"base_executable":sys._base_executable},separators=(",",":")))';
const MAX_PROBE_BYTES = 16384;

export class BackendPythonProbeError extends LifecycleError {
  constructor(code: string, readonly rootExit: BackendRootExit | null) { super(code); }
}

function abortable<T>(operation: Promise<T>, signal: AbortSignal): Promise<T> {
  return new Promise((resolve, reject) => {
    const abort = () => { cleanup(); reject(new LifecycleError('BACKEND_PYTHON_PROBE_INTERRUPTED')); };
    const cleanup = () => signal.removeEventListener('abort', abort);
    signal.addEventListener('abort', abort, { once: true });
    void operation.then((value) => { cleanup(); resolve(value); }, (error: unknown) => { cleanup(); reject(error); });
    if (signal.aborted) abort();
  });
}

async function waitProbeExit(exit: Promise<BackendRootExit>, timeoutMs: number): Promise<BackendRootExit | null> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try { return await Promise.race([exit, new Promise<null>((resolve) => { timer = setTimeout(() => resolve(null), timeoutMs); })]); }
  finally { clearTimeout(timer); }
}

async function probePythonIdentity(plan: LaunchPlan, timeoutMs: number, cleanupMs: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) throw new LifecycleError('BACKEND_STARTUP_CANCELLED');
  let child: ChildProcessWithoutNullStreams;
  try {
    child = spawn(plan.executable, ['-I', '-B', '-c', PYTHON_IDENTITY_SCRIPT], { cwd: plan.cwd, env: environment(),
      shell: false, windowsHide: true, detached: false, stdio: ['pipe', 'pipe', 'pipe'] });
  } catch { throw new BackendPythonProbeError('BACKEND_PYTHON_PROBE_FAILED', null); }
  let rootExit: BackendRootExit | null = null;
  const exit = new Promise<BackendRootExit>((resolve) => {
    const record = (fact: BackendRootExit) => { if (!rootExit) { rootExit = freezeLifecycle(fact); resolve(rootExit); } };
    child.once('exit', (code, exitSignal) => record({ observation: 'exit', code, signal: exitSignal,
      scope: 'backend_process_only', runtimeSafety: 'unverified' }));
    child.on('error', () => {
      if (child.pid === undefined) record({ observation: 'spawn_failed', code: null, signal: null,
        scope: 'backend_process_only', runtimeSafety: 'unverified' });
    });
  });
  child.stdin.on('error', () => {});
  child.stdout.on('error', () => {});
  child.stderr.on('error', () => {});
  const deadline = new AbortController();
  let timedOut = false;
  const abort = () => deadline.abort();
  signal?.addEventListener('abort', abort, { once: true });
  const timer = setTimeout(() => { timedOut = true; deadline.abort(); }, timeoutMs);
  if (signal?.aborted) deadline.abort();
  try {
    const output = await abortable(new Promise<Buffer>((resolve, reject) => {
      const buffer = Buffer.allocUnsafe(MAX_PROBE_BYTES);
      let size = 0;
      let stderrSize = 0;
      let outputEnded = false;
      const fail = (code: string) => reject(new LifecycleError(code));
      child.stdout.on('data', (chunk: Buffer) => {
        if (size + chunk.byteLength > MAX_PROBE_BYTES) { fail('BACKEND_PYTHON_PROBE_LIMIT'); return; }
        buffer.set(chunk, size);
        size += chunk.byteLength;
      });
      child.stderr.on('data', (chunk: Buffer) => {
        stderrSize = Math.min(MAX_PROBE_BYTES + 1, stderrSize + chunk.byteLength);
        if (stderrSize > MAX_PROBE_BYTES) fail('BACKEND_PYTHON_PROBE_LIMIT');
      });
      child.stdout.once('end', () => { outputEnded = true; });
      child.once('error', () => fail('BACKEND_PYTHON_PROBE_FAILED'));
      child.stdout.once('error', () => fail('BACKEND_PYTHON_PROBE_FAILED'));
      child.stderr.once('error', () => fail('BACKEND_PYTHON_PROBE_FAILED'));
      child.once('close', (code, exitSignal) => {
        if (code !== 0 || exitSignal !== null || !outputEnded) { fail('BACKEND_PYTHON_PROBE_FAILED'); return; }
        resolve(Buffer.from(buffer.subarray(0, size)));
      });
      child.stdin.end();
    }), deadline.signal);
    let value: unknown;
    try { value = decodeContractJson(new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(output)); }
    catch { throw new LifecycleError('BACKEND_PYTHON_PROBE_INVALID'); }
    if (value === null || typeof value !== 'object' || Array.isArray(value)
      || Object.keys(value).length !== 2) throw new LifecycleError('BACKEND_PYTHON_PROBE_INVALID');
    const identity = value as { executable?: unknown; base_executable?: unknown };
    const paths = [identity.executable, identity.base_executable];
    if (paths.some((item) => typeof item !== 'string' || item.length > 4096 || item.includes('\0') || !isAbsolute(item))) {
      throw new LifecycleError('BACKEND_PYTHON_PROBE_INVALID');
    }
    const [reported, base] = await abortable(Promise.all(paths.map((item) => realpath(item as string))), deadline.signal);
    const normalize = (item: string) => process.platform === 'win32' ? item.toLowerCase() : item;
    if (normalize(reported!) !== normalize(plan.executable)) throw new LifecycleError('BACKEND_PYTHON_IDENTITY_MISMATCH');
    if (normalize(base!) !== normalize(reported!)) throw new LifecycleError('BACKEND_PYTHON_REDIRECTOR_UNSUPPORTED');
    const identities = await abortable(Promise.all([plan.executable, reported!, base!].map((item) => stat(item, { bigint: true }))), deadline.signal);
    if (identities.some((item) => !item.isFile() || item.dev.toString() !== plan.identity.device || item.ino.toString() !== plan.identity.inode)) {
      throw new LifecycleError('BACKEND_PYTHON_IDENTITY_MISMATCH');
    }
  } catch (error) {
    const code = deadline.signal.aborted ? (timedOut ? 'BACKEND_PYTHON_PROBE_TIMEOUT' : 'BACKEND_STARTUP_CANCELLED')
      : error instanceof LifecycleError ? error.code : 'BACKEND_PYTHON_PROBE_INVALID';
    const cleanupDeadline = Date.now() + cleanupMs;
    await waitProbeExit(exit, Math.min(100, cleanupMs));
    if (!rootExit && child.pid !== undefined) { try { child.kill(); } catch { /* Root exit remains unverified. */ } }
    await waitProbeExit(exit, Math.max(1, cleanupDeadline - Date.now()));
    throw new BackendPythonProbeError(code, rootExit);
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', abort);
    child.stdin.destroy();
    child.stdout.destroy();
    child.stderr.destroy();
  }
}

/** Owns a direct child only. Exit observation never substitutes for runtime/process-tree drain evidence. */
export class OwnedBackend {
  readonly #child: ChildProcessWithoutNullStreams;
  readonly #spawned: Promise<boolean>;
  readonly #exit: Promise<BackendRootExit>;
  readonly #exitWaiters = new Set<(exit: BackendRootExit) => void>();
  readonly #stderrLimit: number;
  #spawnObserved = false;
  #spawnPid: number | undefined;
  #rootExit: BackendRootExit | null = null;
  #phase: OwnedBackendState['phase'] = 'starting';
  #startupError: string | null = null;
  #processError: string | null = null;
  #stderrBytes = 0;
  #stderrLimitReached = false;
  #connection: DesktopLifecycleClient | undefined;
  readonly #listeners = new Set<{ notify: (state: OwnedBackendState) => void }>();

  readonly #ownerPipe: Duplex | undefined;

  private constructor(child: ChildProcessWithoutNullStreams, stderrLimit: number, ownerPipe?: Duplex) {
    this.#child = child;
    this.#ownerPipe = ownerPipe;
    this.#stderrLimit = stderrLimit;
    let markSpawn!: (spawned: boolean) => void;
    let markExit!: (exit: BackendRootExit) => void;
    this.#spawned = new Promise((resolve) => { markSpawn = resolve; });
    this.#exit = new Promise((resolve) => { markExit = resolve; });
    void this.#exit.then((exit) => {
      for (const complete of [...this.#exitWaiters]) complete(exit);
    });
    const recordExit = (exit: BackendRootExit) => {
      if (this.#rootExit) return;
      this.#rootExit = freezeLifecycle(exit);
      this.#phase = 'exited';
      this.#connection?.retire();
      this.#connection = undefined;
      markExit(this.#rootExit);
      this.#child.stdin.destroy();
      this.#child.stdout.destroy();
      this.#child.stderr.destroy();
      this.#ownerPipe?.destroy();
      this.publish();
    };
    child.once('spawn', () => {
      this.#spawnObserved = true;
      this.#spawnPid = child.pid;
      markSpawn(true);
    });
    child.once('exit', (code, signal) => recordExit({ observation: 'exit', code, signal,
      scope: 'backend_process_only', runtimeSafety: 'unverified' }));
    child.on('error', () => {
      this.#processError = 'BACKEND_PROCESS_ERROR';
      if (!this.#spawnObserved && child.pid === undefined) {
        markSpawn(false);
        recordExit({ observation: 'spawn_failed', code: null, signal: null,
          scope: 'backend_process_only', runtimeSafety: 'unverified' });
      } else this.publish();
    });
    // Drain without decoding, retaining or forwarding content, even after the bounded counter saturates.
    child.stderr.on('data', (chunk: Buffer) => {
      this.#stderrLimitReached ||= this.#stderrBytes + chunk.byteLength >= this.#stderrLimit;
      this.#stderrBytes = Math.min(this.#stderrLimit, this.#stderrBytes + chunk.byteLength);
    });
    child.stderr.on('error', () => { this.#processError = 'BACKEND_STDERR_UNAVAILABLE'; this.publish(); });
    // Late pipe errors after handshake teardown must not become unhandled process errors.
    child.stdin.on('error', () => {});
    child.stdout.on('error', () => {});
    const lostOwner = () => {
      if (this.#rootExit) return;
      this.#processError = 'BACKEND_OWNER_PIPE_CLOSED';
      this.#connection?.retire();
      this.publish();
    };
    ownerPipe?.on('error', lostOwner);
    ownerPipe?.once('close', lostOwner);
  }

  static async launch(target: TrustedBackendTarget, negotiation: BackendNegotiation,
    options: BackendLaunchOptions = {}): Promise<BackendLaunchResult> {
    const timeoutMs = options.startupTimeoutMs === undefined ? null : milliseconds(options.startupTimeoutMs, 10_000, 120_000);
    const cleanupMs = milliseconds(options.cleanupTimeoutMs, 5_000, 30_000);
    const probeMs = milliseconds(options.probeTimeoutMs, 5_000, 30_000);
    const stderrLimit = milliseconds(options.stderrByteLimit, 65536, 1048576);
    milliseconds(options.requestTimeoutMs, 15_000, 120_000);
    const codec = new DesktopLifecycleCodec();
    codec.validate('SupportedVersions', negotiation.supportedVersions);
    codec.validate('Capabilities', negotiation.requiredCapabilities);
    if (options.signal?.aborted) throw new LifecycleError('BACKEND_STARTUP_CANCELLED');
    const plan = await resolveTrustedBackendTarget(target);
    if (plan.mode !== 'metadata' && (negotiation.protocolVersion !== 2
      || !BACKEND_AGENT_CAPABILITIES[plan.mode].every((capability) => negotiation.requiredCapabilities.includes(capability)))) {
      throw new LifecycleError('BACKEND_AGENT_NEGOTIATION_REQUIRED');
    }
    if (plan.kind === 'python') await probePythonIdentity(plan, probeMs, cleanupMs, options.signal);
    if (options.signal?.aborted) throw new LifecycleError('BACKEND_STARTUP_CANCELLED');
    const ownerWatch = negotiation.protocolVersion === 2;
    const handshake = new StartupHandshake(negotiation.supportedVersions, negotiation.requiredCapabilities, negotiation.protocolVersion);
    let child: ChildProcessWithoutNullStreams;
    try {
      child = ownerWatch
        ? spawn(plan.executable, [...plan.arguments, '--owner-fd', '3'], { cwd: plan.cwd, env: environment(), shell: false,
          windowsHide: true, detached: false, stdio: ['pipe', 'pipe', 'pipe', 'pipe'] })
        : spawn(plan.executable, [...plan.arguments], { cwd: plan.cwd, env: environment(), shell: false,
          windowsHide: true, detached: false, stdio: ['pipe', 'pipe', 'pipe'] });
    } catch { throw new LifecycleError('BACKEND_SPAWN_FAILED'); }
    const ownerPipe = ownerWatch && child.stdio[3] instanceof Duplex ? child.stdio[3] : undefined;
    const owner = new OwnedBackend(child, stderrLimit, ownerPipe);
    const controller = new AbortController();
    const abort = () => controller.abort();
    options.signal?.addEventListener('abort', abort, { once: true });
    let timedOut = false;
    const startedAt = Date.now();
    const timer = timeoutMs === null ? undefined : setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs);
    if (options.signal?.aborted) controller.abort();
    try {
      const spawned = await owner.waitForSpawn(controller.signal);
      if (!spawned) throw new LifecycleError('BACKEND_SPAWN_FAILED');
      if (ownerWatch && !ownerPipe) throw new LifecycleError('BACKEND_OWNER_PIPE_UNAVAILABLE');
      const remaining = timeoutMs === null ? null : Math.max(1, timeoutMs - (Date.now() - startedAt));
      const connection = await handshake.exchange({ input: child.stdin, output: child.stdout,
        verifyChild: () => owner.originalChildAlive() }, { fetch: options.fetch,
        requestTimeoutMs: options.requestTimeoutMs, handshakeTimeoutMs: remaining, signal: controller.signal });
      if (!owner.originalChildAlive()) { connection.close(); throw new LifecycleError('BACKEND_EXITED_DURING_STARTUP'); }
      owner.#connection = connection;
      owner.#phase = 'listening';
      owner.publish();
      return { ok: true, backend: owner };
    } catch (error) {
      const code = controller.signal.aborted ? (timedOut ? 'BACKEND_STARTUP_TIMEOUT' : 'BACKEND_STARTUP_CANCELLED')
        : error instanceof LifecycleError && error.code === 'HANDSHAKE_TIMEOUT' ? 'BACKEND_STARTUP_TIMEOUT'
        : error instanceof LifecycleError ? error.code : 'BACKEND_STARTUP_FAILED';
      owner.#startupError = code;
      owner.#phase = 'startup_failed';
      owner.publish();
      const cleanupDeadline = Date.now() + cleanupMs;
      owner.#ownerPipe?.destroy();
      // Pipe EOF may precede the exit event; preserve a completed child's actual exit code.
      await owner.waitForExit(Math.min(100, cleanupMs));
      // Only a launch that has never been handed to the workbench may use this cleanup path.
      if (!owner.#rootExit && child.pid !== undefined) {
        try { if (!child.kill()) owner.#processError = 'BACKEND_STARTUP_STOP_UNCONFIRMED'; }
        catch { owner.#processError = 'BACKEND_STARTUP_STOP_UNCONFIRMED'; }
      }
      const exited = await owner.waitForExit(Math.max(1, cleanupDeadline - Date.now()));
      return { ok: false, backend: owner, code, cleanup: exited ? 'root_exit_observed' : 'root_exit_unverified' };
    } finally {
      clearTimeout(timer);
      options.signal?.removeEventListener('abort', abort);
    }
  }

  get state(): OwnedBackendState {
    return freezeLifecycle({ phase: this.#phase, startupError: this.#startupError, processError: this.#processError,
      rootExit: this.#rootExit, stderr: { countedBytes: this.#stderrBytes, limitReached: this.#stderrLimitReached } });
  }

  get connection(): DesktopLifecycleClient {
    if (!this.#connection || !this.originalChildAlive() || this.#phase !== 'listening') throw new LifecycleError('BACKEND_NOT_LISTENING');
    return this.#connection;
  }

  subscribe(listener: (state: OwnedBackendState) => void): () => void {
    if (typeof listener !== 'function' || this.#listeners.size >= 16) throw new LifecycleError('BACKEND_OBSERVER_LIMIT');
    const entry = { notify: listener };
    this.#listeners.add(entry);
    try { listener(this.state); }
    catch { this.#listeners.delete(entry); throw new LifecycleError('BACKEND_OBSERVER_FAILED'); }
    return () => { this.#listeners.delete(entry); };
  }

  async waitForExit(timeoutMs = 5_000, signal?: AbortSignal): Promise<BackendRootExit | null> {
    milliseconds(timeoutMs, 5_000, 120_000);
    if (signal?.aborted) throw new LifecycleError('BACKEND_WAIT_CANCELLED');
    if (this.#rootExit) return this.#rootExit;
    if (this.#exitWaiters.size >= 32) throw new LifecycleError('BACKEND_WAIT_LIMIT');
    return new Promise((resolve, reject) => {
      let done = false;
      const cleanup = () => { clearTimeout(timer); signal?.removeEventListener('abort', abort); this.#exitWaiters.delete(complete); };
      const abort = () => {
        if (done) return;
        done = true;
        cleanup();
        reject(new LifecycleError('BACKEND_WAIT_CANCELLED'));
      };
      const timer = setTimeout(() => {
        if (done) return;
        done = true;
        cleanup();
        resolve(null);
      }, timeoutMs);
      signal?.addEventListener('abort', abort, { once: true });
      const complete = (exit: BackendRootExit) => {
        if (done) return;
        done = true;
        cleanup();
        resolve(exit);
      };
      this.#exitWaiters.add(complete);
      if (signal?.aborted) abort();
    });
  }

  /** Release observers after root exit; no method here terminates an established backend. */
  disposeAfterExit(): void {
    if (!this.#rootExit) throw new LifecycleError('BACKEND_STILL_RUNNING');
    this.#connection?.close();
    this.#connection = undefined;
    this.#listeners.clear();
  }

  private originalChildAlive(): boolean {
    return this.#spawnObserved && this.#spawnPid !== undefined && this.#child.pid === this.#spawnPid
      && (!this.#ownerPipe || !this.#ownerPipe.destroyed)
      && this.#child.exitCode === null && this.#child.signalCode === null && !this.#child.killed && this.#rootExit === null;
  }

  private waitForSpawn(signal: AbortSignal): Promise<boolean> {
    if (signal.aborted) return Promise.reject(new LifecycleError('BACKEND_STARTUP_CANCELLED'));
    return new Promise((resolve, reject) => {
      const abort = () => { cleanup(); reject(new LifecycleError('BACKEND_STARTUP_CANCELLED')); };
      const cleanup = () => signal.removeEventListener('abort', abort);
      signal.addEventListener('abort', abort, { once: true });
      void this.#spawned.then((spawned) => { cleanup(); resolve(spawned); });
      if (signal.aborted) abort();
    });
  }

  private publish(): void {
    const state = this.state;
    for (const entry of [...this.#listeners]) {
      if (!this.#listeners.has(entry)) continue;
      try { entry.notify(state); }
      catch { this.#listeners.delete(entry); }
    }
  }
}
