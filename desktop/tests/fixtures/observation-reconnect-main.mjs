import { dialog, ipcMain } from 'electron';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

/** The lifecycle is a fixture; main IPC, preload, transport, codec and store are original. */
export async function install({ compiled, binding }) {
  const load = (name) => import(pathToFileURL(path.join(compiled, `main/backend/${name}.js`)).href);
  const { ApplicationBackend } = await load('applicationBackend');
  const { BackendHttpTransport } = await load('httpTransport');
  const { LogicalObservationCodec } = await load('logicalObservationCodec');
  const { FrozenV2BackendContractCodec } = await load('contractCodec');
  const { RunStore } = await load('runStore');
  const logical = new BackendHttpTransport(binding, new LogicalObservationCodec(), { observationProtocol: 'logical-observation.v1' });
  const legacy = new BackendHttpTransport(binding, new FrozenV2BackendContractCodec());
  const state = { phase: 'ready', health: 'healthy', capabilities: ['run.observe', 'logical-observation.v1'],
    code: null, backendExit: null, shutdown: null };
  const facts = globalThis.observationFixture = { state, transportAvailable: true, stores: [], retryStores: [], calls: {}, shutdowns: 0 };
  const storeIds = new WeakMap();
  const subscribe = RunStore.prototype.subscribe, retry = RunStore.prototype.retry;
  RunStore.prototype.subscribe = function (...args) {
    if (!storeIds.has(this)) { storeIds.set(this, facts.stores.length + 1); facts.stores.push(this.state.selection); }
    return subscribe.apply(this, args);
  };
  RunStore.prototype.retry = function (...args) {
    facts.retryStores.push(storeIds.get(this));
    return retry.apply(this, args);
  };
  Object.defineProperty(ApplicationBackend.prototype, 'state', { get: () => state });
  ApplicationBackend.prototype.start = async () => {};
  ApplicationBackend.prototype.status = async () => state;
  ApplicationBackend.prototype.logicalObservationTransport = () => facts.transportAvailable ? logical : undefined;
  ApplicationBackend.prototype.observationTransport = () => facts.transportAvailable ? legacy : undefined;
  ApplicationBackend.prototype.cancelAndExit = async () => {
    facts.shutdowns++; logical.disconnect(); legacy.disconnect(); state.phase = 'stopped'; return true;
  };
  const handle = ipcMain.handle.bind(ipcMain);
  ipcMain.handle = (channel, listener) => handle(channel, (...args) => {
    facts.calls[channel] = (facts.calls[channel] ?? 0) + 1;
    return listener(...args);
  });
  dialog.showMessageBox = async (...args) => {
    const options = args.at(-1);
    if (!/Cancel unfinished tasks|取消未结束任务/.test(options.message)) throw Error('Unexpected dialog');
    return { response: 1, checkboxChecked: false };
  };
  await import(pathToFileURL(path.join(compiled, 'main/index.js')).href);
}
