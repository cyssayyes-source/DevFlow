import type { ProviderConnectionBinding, ProviderConnectionRequest, ProviderConnectionResult } from '../shared/providerConnection';
import type { RunObservationBridge } from '../shared/runObservation';
import type { RunControlBridge } from '../shared/runControl';

declare global {
  interface Window {
    devflowDesktop?: RunObservationBridge & RunControlBridge & {
      selectWorkspaceDirectory: () => Promise<{ path: string; name: string } | null>;
      prepareProviderConnection: (request: ProviderConnectionRequest) => Promise<ProviderConnectionBinding>;
      testProviderConnection: (bindingId: string) => Promise<ProviderConnectionResult>;
      cancelProviderConnection: () => Promise<void>;
    };
  }
}
