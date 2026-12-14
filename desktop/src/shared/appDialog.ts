export interface AppDialogRequest {
  readonly id: string;
  readonly kind: 'message' | 'picker';
  readonly title: string;
  readonly message: string;
  readonly detail?: string;
  readonly buttons?: readonly string[];
  readonly pickerKind?: 'directory' | 'file';
  readonly initialPath?: string;
  readonly extensions?: readonly string[];
}
export interface AppDialogResult { readonly response: number; readonly canceled?: boolean; readonly filePaths?: readonly string[] }
