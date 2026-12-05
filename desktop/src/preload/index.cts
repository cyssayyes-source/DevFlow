import { contextBridge, ipcRenderer } from 'electron';
import type { ProviderConnectionBinding, ProviderConnectionRequest, ProviderConnectionResult } from '../shared/providerConnection.js';

contextBridge.exposeInMainWorld('devflowDesktop', Object.freeze({
  selectWorkspaceDirectory: (): Promise<{ path: string; name: string } | null> =>
    ipcRenderer.invoke('workspace:select-directory'),
  prepareProviderConnection: (request: ProviderConnectionRequest): Promise<ProviderConnectionBinding> =>
    ipcRenderer.invoke('provider:prepare-connection', request),
  testProviderConnection: (bindingId: string): Promise<ProviderConnectionResult> =>
    ipcRenderer.invoke('provider:test-connection', bindingId),
  cancelProviderConnection: (): Promise<void> => ipcRenderer.invoke('provider:cancel-connection'),
}));
