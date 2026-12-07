import type { WorkbenchSettings } from './types';

export const DEFAULT_SETTINGS: WorkbenchSettings = {
  locale: 'zh-CN',
  theme: 'light',
  modelName: '',
  serviceUrl: 'http://127.0.0.1:8000',
  permission: 'ask',
  selectedProviderId: '',
  displayName: '',
  providers: [],
  generationOptions: { thinking: false, streaming: true },
  maxLoops: null,
  tools: { list_files: true, read_file: true, search_text: true, apply_patch: true, execute_process: true, git_observe: true },
  terminal: { shell: 'powershell', timeoutSeconds: 120, maxOutputLines: 2000 },
  memory: { enabled: true, entries: [] },
};
