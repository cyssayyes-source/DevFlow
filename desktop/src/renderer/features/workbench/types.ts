export type Workspace = { id: string; name: string; path: string };

export type ConversationMessage = {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  activity?: string[];
  fileIds?: string[];
  preview?: boolean;
};

export type Conversation = {
  id: string;
  workspaceId: string;
  title: string;
  updatedAt: number;
  archived: boolean;
  draft: string;
  messages: ConversationMessage[];
};

export type PermissionPreset = 'deny' | 'ask' | 'allow';
export type SettingsSection = 'general' | 'providers' | 'tools' | 'terminal' | 'memory' | 'skills';
export type ToolName = 'list_files' | 'read_file' | 'search_text' | 'apply_patch' | 'execute_process' | 'git_observe';

export type ProviderConfig = {
  id: string;
  name: string;
  protocol: 'openai-compatible' | 'anthropic' | 'gemini';
  baseUrl: string;
  credentialEnv: string;
  credentialRef?: string;
  providerType?: 'openai' | 'deepseek' | 'openai-compatible' | 'anthropic' | 'kimi' | 'glm' | 'gemini' | 'qwen' | 'siliconflow' | 'groq' | 'mistral' | 'xai';
  models: string[];
  enabled: boolean;
};

export type MemoryEntry = {
  id: string;
  title: string;
  content: string;
  workspaceId: string;
  enabled: boolean;
};

export type WorkbenchSettings = {
  locale: 'zh-CN' | 'en';
  theme: 'light' | 'dark' | 'system';
  modelName: string;
  serviceUrl: string;
  permission: PermissionPreset;
  selectedProviderId: string;
  displayName: string;
  providers: ProviderConfig[];
  generationOptions: { thinking: boolean; streaming: boolean };
  maxLoops: number | null;
  tools: Record<ToolName, boolean>;
  terminal: { shell: 'powershell' | 'cmd' | 'bash'; timeoutSeconds: number; maxOutputLines: number };
  memory: { enabled: boolean; entries: MemoryEntry[] };
};

export type FileArtifact = {
  id: string;
  path: string;
  language: string;
  content: string;
};

export type WorkbenchData = {
  version: 1;
  workspaces: Workspace[];
  conversations: Conversation[];
  activeConversationId: string;
  settings: WorkbenchSettings;
};
