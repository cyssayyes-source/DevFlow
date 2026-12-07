export interface WorkspaceDirectorySelection {
  readonly selectionId: string;
  readonly path: string;
  readonly name: string;
}

export interface WorkspaceDirectoryBridge {
  selectWorkspaceDirectory(): Promise<WorkspaceDirectorySelection | null>;
  cancelWorkspaceDirectory(): Promise<void>;
}
