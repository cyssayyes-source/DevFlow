import type { ProviderConnectionBinding, ProviderConnectionRequest, ProviderConnectionResult } from '../shared/providerConnection';

declare global {
  interface Window {
    devflowDesktop?: {
      selectWorkspaceDirectory: () => Promise<{ path: string; name: string } | null>;
      prepareProviderConnection: (request: ProviderConnectionRequest) => Promise<ProviderConnectionBinding>;
      testProviderConnection: (bindingId: string) => Promise<ProviderConnectionResult>;
      cancelProviderConnection: () => Promise<void>;
    };
  }
}
