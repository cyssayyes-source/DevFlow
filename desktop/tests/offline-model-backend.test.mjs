import assert from 'node:assert/strict';
import path from 'node:path';
import { test } from 'node:test';
import { OfflineModelSettings } from '../dist/electron/main/offlineModelSettings.js';
import { OfflineModelSelection } from '../dist/electron/main/offlineModel.js';
import { OfflineModelIpc } from '../dist/electron/main/offlineModelIpc.js';
import { LocalIndexError } from '../dist/electron/main/backend/localIndexClient.js';
import { offlineModelSource } from '../dist/electron/main/offlineModel.generated.js';
const gate = () => { let resolve; const promise = new Promise((yes) => { resolve = yes; }); return { promise, resolve }; };
const fact = { directory: path.resolve('original-model'), verifiedAt: '2026-12-08T00:00:00.000Z',
  manifestSha256: offlineModelSource.sha256, bytes: 252139978, files: 6 };
function fixture({ failSelect = false, failDisable = false } = {}) {
  let value = { enabled: false, model_ready: false, model_error_code: null, model_selected: false, settings_revision: 0 };
  let entries = [], connected = true; const calls = [];
  const client = {
    async status() { calls.push('status'); return { status: { ...value } }; },
    async selectModel(directory, revision) {
      calls.push(['select', directory, revision]);
      if (failSelect) throw new LocalIndexError('INDEX_MODEL_MISMATCH');
      assert.equal(revision, value.settings_revision);
      value = { ...value, model_selected: true, model_ready: value.enabled, settings_revision: revision + 1 }; return { status: value };
    },
    async setEnabled(enabled, revision) {
      calls.push(['enabled', enabled, revision]);
      if (!enabled && failDisable) throw new LocalIndexError('SERVICE_UNAVAILABLE');
      assert.equal(revision, value.settings_revision);
      value = { ...value, enabled, model_ready: enabled && value.model_selected, settings_revision: revision + 1 }; return { status: value };
    },
  };
  const preferences = { async load() { return entries; }, async save(next) { calls.push('save'); entries = next; } };
  const options = { client: () => connected ? client : undefined, confirmDownload: async () => true };
  return { client, preferences, options, calls, disconnect: () => { connected = false; }, entries: () => entries };
}
const picker = async () => ({ canceled: false, filePaths: [fact.directory] });
const selection = () => new OfflineModelSelection({ verify: async () => fact });

test('trusted original selection reaches backend without enabling it; toggle and forget use fresh original CAS', async () => {
  const f = fixture(), settings = new OfflineModelSettings(f.preferences, selection, undefined, f.options);
  await settings.select(picker, () => true);
  assert.equal(settings.state.backend.connected, true); assert.equal(settings.state.backend.enabled, false);
  assert.equal(settings.state.runtimeAvailable, false);
  assert.deepEqual(f.calls.slice(0, 3), ['save', 'status', ['select', fact.directory, 0]]);
  await settings.setEnabled(true, () => true); assert.equal(settings.state.runtimeAvailable, true);
  await settings.forget(() => true); assert.equal(settings.state.selection, null); assert.equal(settings.state.backend.enabled, false);
  assert.deepEqual(f.calls.slice(-3), ['status', ['enabled', false, 2], 'save']);
  await settings.close();
});

test('backend select refusal preserves original verified metadata and download acceptance/files', async () => {
  for (const download of [false, true]) {
    const f = fixture({ failSelect: true }); let accepted = false, rolledBack = false;
    const downloader = { async install(options) {
      try { await options.accept(fact); accepted = true; } catch (error) { rolledBack = true; throw error; }
    } };
    const settings = new OfflineModelSettings(f.preferences, selection, downloader, f.options);
    if (download) await settings.download(offlineModelSource.sha256, () => true); else await settings.select(picker, () => true);
    assert.equal(settings.state.selection.verification, 'verified'); assert.equal(f.entries().length, 1);
    assert.equal(settings.state.errorCode, null); assert.equal(settings.state.backend.errorCode, 'INDEX_MODEL_MISMATCH');
    assert.equal(rolledBack, false); if (download) assert.equal(accepted, true);
    await settings.close();
  }
});

test('unavailable/failed backend cannot report stale readiness or forget an enabled model', async () => {
  const f = fixture({ failDisable: true }), settings = new OfflineModelSettings(f.preferences, selection, undefined, f.options);
  await settings.select(picker, () => true); await settings.setEnabled(true, () => true);
  await settings.forget(() => true);
  assert.equal(settings.state.selection.verification, 'verified'); assert.equal(f.entries().length, 1);
  assert.equal(settings.state.runtimeAvailable, false); assert.equal(settings.state.backend.errorCode, 'SERVICE_UNAVAILABLE');
  f.disconnect(); await settings.refreshBackend();
  assert.equal(settings.state.backend.connected, false); assert.equal(settings.state.runtimeAvailable, false);
  await settings.close();
});

test('root exit immediately invalidates cached readiness even during a retained native download confirmation', async () => {
  const f = fixture(), entered = gate(), release = gate();
  const settings = new OfflineModelSettings(f.preferences, selection, { async install() { throw new Error('No install'); } },
    { ...f.options, confirmDownload: async () => { entered.resolve(); return release.promise; } });
  await settings.select(picker, () => true); await settings.setEnabled(true, () => true);
  assert.equal(settings.state.runtimeAvailable, true);
  const pending = settings.download(offlineModelSource.sha256, () => true); await entered.promise;
  f.disconnect(); assert.equal(settings.state.runtimeAvailable, false); assert.equal(settings.state.backend.connected, false);
  release.resolve(false); await pending; await settings.close();
});

test('refresh is coalesced and close aborts/joins original management request', async () => {
  const entered = gate(), release = gate(); let signal, calls = 0;
  const client = { async status(input) { calls++; signal = input; entered.resolve(); await release.promise; return { status: {
    enabled: true, model_ready: true, model_selected: true, settings_revision: 1, model_error_code: null } }; } };
  const settings = new OfflineModelSettings({ load: async () => [], save: async () => {} }, selection, undefined,
    { client: () => client, confirmDownload: async () => true });
  await settings.initialize(); const refresh = settings.refreshBackend();
  assert.equal(settings.refreshBackend(), refresh); await entered.promise;
  let closed = false; const closing = settings.close().then(() => { closed = true; });
  await new Promise((resolve) => setImmediate(resolve)); assert.equal(signal.aborted, true); assert.equal(closed, false);
  release.resolve(); await refresh; await closing;
  assert.equal(calls, 1); assert.equal(settings.state.phase, 'closed'); assert.equal(settings.state.runtimeAvailable, false);
});

test('native confirmation denial/navigation/close never start downloader, and close retains original dialog', async () => {
  for (const outcome of ['deny', 'navigate', 'close']) {
    const entered = gate(), release = gate(); let current = true, installs = 0, saves = 0;
    const settings = new OfflineModelSettings({ load: async () => [], save: async () => { saves++; } }, selection,
      { async install() { installs++; } }, { client: () => undefined,
        confirmDownload: async () => { entered.resolve(); return release.promise; } });
    const pending = settings.download(offlineModelSource.sha256, () => current); await entered.promise;
    let closed = false, closing;
    if (outcome === 'navigate') current = false;
    if (outcome === 'close') { closing = settings.close().then(() => { closed = true; }); await new Promise((resolve) => setImmediate(resolve)); assert.equal(closed, false); }
    release.resolve(outcome !== 'deny'); await pending; await closing;
    assert.equal(installs, 0); assert.equal(saves, 0); assert.equal(settings.state.errorCode, 'OFFLINE_MODEL_CANCELLED');
    await settings.close();
  }
});

test('new toggle IPC admits only one boolean from the original renderer and state reads real backend', async () => {
  const f = fixture(), handlers = new Map(), original = {}, settings = new OfflineModelSettings(f.preferences, selection, undefined, f.options);
  const ipc = new OfflineModelIpc({ handle: (name, handler) => handlers.set(name, handler), removeHandler: (name) => handlers.delete(name) },
    (event) => event === original, settings, { open: picker, dismiss() {} });
  const toggle = handlers.get('offline-model:set-enabled');
  for (const args of [[], [1], ['true'], [{ enabled: true }], [true, fact.directory]]) {
    assert.equal((await toggle(original, ...args)).code, 'OFFLINE_MODEL_INVALID_REQUEST');
  }
  assert.equal((await toggle({}, true)).code, 'OFFLINE_MODEL_UNAVAILABLE'); assert.equal(f.calls.length, 0);
  const status = await handlers.get('offline-model:state')(original);
  assert.equal(status.state.backend.connected, true); assert.deepEqual(f.calls, ['status']);
  const result = await toggle(original, true); assert.equal(result.state.backend.enabled, true); assert.equal(result.state.runtimeAvailable, false);
  await ipc.close();
});
