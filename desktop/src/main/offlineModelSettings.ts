import { isAbsolute } from 'node:path';
import { randomUUID } from 'node:crypto';
import type { OfflineModelView } from '../shared/offlineModel.js';
import { EncryptedGenerationJournal } from './backend/encryptedGenerationJournal.js';
import type { ProviderSecretStorage } from './providerCredentials.js';
import { OfflineModelError, OfflineModelSelection } from './offlineModel.js';
import { offlineModelBytes, offlineModelManifest, offlineModelSource } from './offlineModel.generated.js';
import type { ModelDownloader } from './offlineModelDownload.js';
import { LocalIndexError, type LocalIndexManagementClient, type LocalIndexStatusResult } from './backend/localIndexClient.js';

export interface SavedOfflineModel {
  readonly id: string; readonly directory: string; readonly verifiedAt: string; readonly manifestSha256: string;
}
export interface OfflineModelPreferences {
  load(): Promise<readonly SavedOfflineModel[]>;
  save(entries: readonly SavedOfflineModel[]): Promise<void>;
}
function validate(input: unknown): readonly SavedOfflineModel[] {
  if (!Array.isArray(input) || input.length > 1) throw new Error('OFFLINE_MODEL_STORAGE_FAILED');
  return Object.freeze(input.map((value: unknown) => {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('OFFLINE_MODEL_STORAGE_FAILED');
    const item = value as Record<string, unknown>;
    if (Object.keys(item).sort().join(',') !== 'directory,id,manifestSha256,verifiedAt'
      || typeof item.id !== 'string' || !/^[a-f0-9-]{36}$/.test(item.id)
      || typeof item.directory !== 'string' || !isAbsolute(item.directory) || item.directory.length > 4096 || item.directory.includes('\0')
      || typeof item.verifiedAt !== 'string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(item.verifiedAt)
      || !Number.isFinite(Date.parse(item.verifiedAt))
      || typeof item.manifestSha256 !== 'string' || !/^[a-f0-9]{64}$/.test(item.manifestSha256)) throw new Error('OFFLINE_MODEL_STORAGE_FAILED');
    return Object.freeze({ id: item.id, directory: item.directory, verifiedAt: item.verifiedAt, manifestSha256: item.manifestSha256 });
  }));
}

export function offlineModelPreferences(directory: string, storage: ProviderSecretStorage): OfflineModelPreferences {
  const journal = new EncryptedGenerationJournal(directory, 'offline-model.bin', storage, validate, 'OFFLINE_MODEL_STORAGE_FAILED');
  return { load: () => journal.load(), save: (entries) => journal.save(entries) };
}

const model = Object.freeze({ name: offlineModelManifest.model, revision: offlineModelManifest.revision, manifestSha256: offlineModelSource.sha256,
  downloadSizeBytes: offlineModelBytes, files: Object.keys(offlineModelManifest.files).length });
type Picker = Parameters<OfflineModelSelection['select']>[0];
export interface OfflineModelBackendOptions {
  readonly client: () => LocalIndexManagementClient | undefined;
  readonly confirmDownload: () => Promise<boolean>;
}
const disconnected = (errorCode: string | null = null): OfflineModelView['backend'] => Object.freeze({
  connected: false, enabled: false, modelReady: false, modelSelected: false, settingsRevision: null, errorCode,
});

/** Saved metadata is never a runtime lease and never causes a startup model read. */
export class OfflineModelSettings {
  #selection: OfflineModelView['selection'] = null;
  #phase: OfflineModelView['phase'] = 'loading';
  #error: string | null = null;
  #storageFailed = false;
  #closed = false;
  #loading: Promise<void> | undefined;
  #forgetting: Promise<void> | undefined;
  #active: { owner: OfflineModelSelection; done: Promise<void> } | null = null;
  #download: { id: string; abort: AbortController; done: Promise<void> } | null = null;
  #progress: OfflineModelView['progress'] = null;
  #last: OfflineModelView | undefined;
  #revision = 0;
  #backend = disconnected();
  #backendClient: LocalIndexManagementClient | undefined;
  #refresh: Promise<void> | undefined;
  #lastRefresh = 0;
  #setting: Promise<void> | undefined;
  #requests = new Map<AbortController, Promise<void>>();
  constructor(private readonly preferences: OfflineModelPreferences,
    private readonly createSelection: () => OfflineModelSelection = () => new OfflineModelSelection(),
    private readonly downloader?: ModelDownloader,
    private readonly backendOptions?: OfflineModelBackendOptions) {}

  get state(): OfflineModelView {
    if (this.#backend.connected) {
      try {
        if (this.backendOptions?.client() !== this.#backendClient) this.#backendFailure(new LocalIndexError('INDEX_INSTANCE_CHANGED'));
      } catch { this.#backendFailure(new LocalIndexError('INDEX_BACKEND_UNAVAILABLE')); }
    }
    const current = this.#active?.owner.state;
    const value = { phase: this.#phase === 'selecting' && current ? current.phase : this.#phase,
      operationId: current?.operationId ?? this.#download?.id ?? null, model, selection: this.#selection,
      progress: current?.progress ?? this.#progress, errorCode: this.#error, backend: this.#backend,
      runtimeAvailable: this.#backend.connected && this.#backend.enabled && this.#backend.modelReady };
    const previous = this.#last;
    if (!previous || JSON.stringify(value) !== JSON.stringify({ ...previous, revision: undefined })) {
      this.#last = Object.freeze({ ...value, revision: ++this.#revision });
    }
    return this.#last!;
  }
  initialize(): Promise<void> {
    return this.#loading ??= (async () => {
      try {
        const entries = validate(await this.preferences.load()), saved = entries[0];
        if (saved) this.#selection = Object.freeze({ id: saved.id, directory: saved.directory,
          verifiedAt: saved.verifiedAt, verification: 'unverified' });
      } catch { this.#storageFailed = true; this.#error = 'OFFLINE_MODEL_STORAGE_FAILED'; }
      finally { this.#phase = this.#closed ? 'closed' : 'idle'; }
    })();
  }
  #ready(): void {
    if (this.#closed) throw new OfflineModelError('OFFLINE_MODEL_CLOSED');
    if (this.#phase !== 'idle' || this.#active || this.#download) throw new OfflineModelError('OFFLINE_MODEL_BUSY');
  }
  refreshBackend(): Promise<void> {
    if (this.#closed || !this.backendOptions || this.#phase !== 'idle') return Promise.resolve();
    if (this.#refresh) return this.#refresh;
    if (Date.now() - this.#lastRefresh < 1000) return Promise.resolve();
    this.#lastRefresh = Date.now();
    const pending = this.#requestBackend(async (client, signal) => this.#applyBackend(await client.status(signal), client))
      .catch((error: unknown) => this.#backendFailure(error));
    this.#refresh = pending.finally(() => { this.#refresh = undefined; });
    return this.#refresh;
  }
  #applyBackend(result: LocalIndexStatusResult, client: LocalIndexManagementClient): void {
    if (this.#closed) return;
    if (this.backendOptions?.client() !== client) throw new LocalIndexError('INDEX_INSTANCE_CHANGED');
    const status = result.status;
    this.#backendClient = client;
    this.#backend = Object.freeze({ connected: true, enabled: status.enabled, modelReady: status.model_ready,
      modelSelected: status.model_selected, settingsRevision: status.settings_revision, errorCode: status.model_error_code });
  }
  #backendFailure(error: unknown): void {
    this.#backendClient = undefined;
    this.#backend = disconnected(error instanceof LocalIndexError ? error.code : 'INDEX_BACKEND_UNAVAILABLE');
  }
  #requestBackend(work: (client: LocalIndexManagementClient, signal: AbortSignal) => Promise<void>): Promise<void> {
    const controller = new AbortController();
    const done = Promise.resolve().then(async () => {
      if (this.#closed) throw new LocalIndexError('INDEX_CLOSED');
      const client = this.backendOptions?.client();
      if (!client) throw new LocalIndexError('INDEX_BACKEND_UNAVAILABLE');
      await work(client, controller.signal);
      if (this.backendOptions?.client() !== client) throw new LocalIndexError('INDEX_INSTANCE_CHANGED');
    }).finally(() => { this.#requests.delete(controller); });
    this.#requests.set(controller, done);
    return done;
  }
  async #syncSelection(directory: string, isCurrent: () => boolean): Promise<void> {
    if (!this.backendOptions || this.#closed || !isCurrent()) return;
    await this.#refresh;
    try {
      await this.#requestBackend(async (client, signal) => {
        const previous = await client.status(signal);
        if (this.#closed || !isCurrent()) throw new LocalIndexError('INDEX_CANCELLED');
        this.#applyBackend(await client.selectModel(directory, previous.status.settings_revision, signal), client);
      });
    } catch (error) { this.#backendFailure(error); }
  }
  async setEnabled(enabled: boolean, isCurrent: () => boolean): Promise<void> {
    await this.initialize(); this.#ready();
    if (!isCurrent()) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
    this.#phase = 'saving'; this.#error = null;
    this.#setting = (async () => {
      try {
        await this.#refresh;
        await this.#requestBackend(async (client, signal) => {
          const previous = await client.status(signal);
          if (this.#closed || !isCurrent()) throw new LocalIndexError('INDEX_CANCELLED');
          this.#applyBackend(await client.setEnabled(enabled, previous.status.settings_revision, signal), client);
        });
      } catch (error) { this.#backendFailure(error); }
      finally { this.#phase = this.#closed ? 'closed' : 'idle'; }
    })();
    await this.#setting;
  }
  async select(picker: Picker, isCurrent: () => boolean): Promise<void> {
    await this.initialize();
    this.#ready();
    if (this.#storageFailed) throw new Error('OFFLINE_MODEL_STORAGE_FAILED');
    if (!isCurrent()) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
    return this.#check(picker, isCurrent, false);
  }
  async verify(isCurrent: () => boolean): Promise<void> {
    await this.initialize();
    this.#ready();
    const saved = this.#selection;
    if (!saved) throw new OfflineModelError('OFFLINE_MODEL_NOT_READY');
    if (!isCurrent()) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
    return this.#check(async () => ({ canceled: false, filePaths: [saved.directory] }), isCurrent, true);
  }
  #check(picker: Picker, isCurrent: () => boolean, recheck: boolean): Promise<void> {
    const owner = this.createSelection();
    this.#error = null; this.#progress = null; this.#phase = 'selecting';
    if (recheck && this.#selection) this.#selection = Object.freeze({ ...this.#selection, verification: 'unverified' });
    const done = Promise.resolve().then(async () => {
      try {
        const checked = await owner.select(() => {
          if (this.#closed || !isCurrent()) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
          return picker();
        }, isCurrent);
        if (checked.errorCode || !checked.selection) {
          this.#error = checked.errorCode ?? 'OFFLINE_MODEL_NOT_READY';
          if (recheck && this.#selection && this.#error !== 'OFFLINE_MODEL_CANCELLED') {
            this.#selection = Object.freeze({ ...this.#selection, verification: 'failed' });
          }
          return;
        }
        if (this.#closed || !isCurrent()) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
        const selected = checked.selection;
        const saved = { id: recheck ? this.#selection!.id : selected.id, directory: selected.directory,
          verifiedAt: selected.verifiedAt, manifestSha256: offlineModelSource.sha256 };
        // Persistence is the commit point; cancellation cannot undo an atomic save already in flight.
        this.#phase = 'saving';
        await this.preferences.save([saved]);
        this.#selection = Object.freeze({ id: saved.id, directory: saved.directory,
          verifiedAt: saved.verifiedAt, verification: 'verified' });
        await this.#syncSelection(saved.directory, isCurrent);
      } catch (error) {
        this.#error = error instanceof OfflineModelError ? error.code : 'OFFLINE_MODEL_STORAGE_FAILED';
        if (recheck && this.#selection) this.#selection = Object.freeze({ ...this.#selection, verification: 'unverified' });
      } finally {
        await owner.close();
        this.#active = null; this.#phase = this.#closed ? 'closed' : 'idle';
      }
    });
    this.#active = { owner, done };
    return done;
  }
  async cancel(id: string): Promise<void> {
    const download = this.#download;
    if (download && download.id === id) { download.abort.abort(); await download.done; return; }
    const active = this.#active;
    if (active && active.owner.state.operationId === id) {
      await active.owner.cancel(id);
      await active.done;
    }
  }
  async download(manifest: string, isCurrent: () => boolean): Promise<void> {
    await this.initialize(); this.#ready();
    if (this.#storageFailed) throw new Error('OFFLINE_MODEL_STORAGE_FAILED');
    if (!this.downloader || manifest !== offlineModelSource.sha256) throw new OfflineModelError('OFFLINE_MODEL_INVALID_SELECTION');
    if (!isCurrent()) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
    const abort = new AbortController(), id = randomUUID();
    this.#phase = this.backendOptions ? 'selecting' : 'downloading'; this.#error = null; this.#progress = null;
    const done = Promise.resolve().then(async () => {
      try {
        if (this.#closed || !isCurrent()) abort.abort();
        if (this.backendOptions && !abort.signal.aborted && !await this.backendOptions.confirmDownload()) abort.abort();
        if (this.#closed || !isCurrent()) abort.abort();
        if (abort.signal.aborted) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
        this.#phase = 'downloading';
        await this.downloader!.install({ signal: abort.signal,
          phase: (phase) => { this.#phase = phase; },
          progress: (progress) => { this.#progress = progress; },
          accept: async (selected) => {
            if (abort.signal.aborted || this.#closed || !isCurrent()) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
            this.#phase = 'saving';
            const saved = { id: randomUUID(), directory: selected.directory, verifiedAt: selected.verifiedAt, manifestSha256: selected.manifestSha256 };
            try { await this.preferences.save([saved]); }
            catch { throw new OfflineModelError('OFFLINE_MODEL_STORAGE_FAILED'); }
            this.#selection = Object.freeze({ id: saved.id, directory: saved.directory, verifiedAt: saved.verifiedAt, verification: 'verified' });
          } });
        // Installation acceptance owns rollback; sync only after the downloader has retained its files.
        if (this.#selection) await this.#syncSelection(this.#selection.directory, isCurrent);
      } catch (error) { this.#error = error instanceof OfflineModelError ? error.code : 'OFFLINE_MODEL_STORAGE_FAILED'; }
      finally { this.#download = null; this.#phase = this.#closed ? 'closed' : 'idle'; }
    });
    this.#download = { id, abort, done };
    return done;
  }
  async forget(isCurrent: () => boolean): Promise<void> {
    await this.initialize(); this.#ready();
    if (!isCurrent()) throw new OfflineModelError('OFFLINE_MODEL_CANCELLED');
    this.#phase = 'saving';
    this.#forgetting = (async () => {
      try {
        if (this.backendOptions) {
          await this.#refresh;
          await this.#requestBackend(async (client, signal) => {
            const previous = await client.status(signal);
            if (this.#closed || !isCurrent()) throw new LocalIndexError('INDEX_CANCELLED');
            this.#applyBackend(await client.setEnabled(false, previous.status.settings_revision, signal), client);
          });
        }
        await this.preferences.save([]); this.#selection = null; this.#error = null; this.#storageFailed = false;
      } catch (error) {
        if (error instanceof LocalIndexError) this.#backendFailure(error);
        else this.#error = 'OFFLINE_MODEL_STORAGE_FAILED';
      }
      finally { this.#phase = this.#closed ? 'closed' : 'idle'; }
    })();
    await this.#forgetting;
  }
  async close(): Promise<void> {
    this.#closed = true;
    this.#backendClient = undefined;
    this.#backend = disconnected();
    for (const controller of this.#requests.keys()) controller.abort();
    const download = this.#download;
    download?.abort.abort();
    await this.#loading;
    await this.#forgetting;
    await this.#setting;
    const active = this.#active;
    if (active) { await active.owner.close(); await active.done; }
    await download?.done;
    await Promise.allSettled(this.#requests.values());
    this.#phase = 'closed';
  }
}
