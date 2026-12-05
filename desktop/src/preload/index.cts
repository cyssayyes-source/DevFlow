import { contextBridge, ipcRenderer } from 'electron';

contextBridge.exposeInMainWorld('devflowDesktop', Object.freeze({
  selectWorkspaceDirectory: (): Promise<{ path: string; name: string } | null> =>
    ipcRenderer.invoke('workspace:select-directory'),
}));
