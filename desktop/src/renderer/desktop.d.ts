import type { ProviderConnectionBinding, ProviderConnectionRequest, ProviderConnectionResult } from '../shared/providerConnection';
import type { RunObservationBridge } from '../shared/runObservation';

declare global {
  interface Window {
    devflowDesktop?: RunObservationBridge & {
      selectWorkspaceDirectory: () => Promise<{ path: string; name: string } | null>;
      prepareProviderConnection: (request: ProviderConnectionRequest) => Promise<ProviderConnectionBinding>;
      testProviderConnection: (bindingId: string) => Promise<ProviderConnectionResult>;
      cancelProviderConnection: () => Promise<void>;
    };
  }
}
