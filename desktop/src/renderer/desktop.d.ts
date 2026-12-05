export {};

declare global {
  interface Window {
    devflowDesktop?: {
      selectWorkspaceDirectory: () => Promise<{ path: string; name: string } | null>;
    };
  }
}
