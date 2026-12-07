import { useCallback, useEffect, useRef, useState } from 'react';
import { FILE_ARTIFACTS } from './fixtures';
import { DEFAULT_SETTINGS } from './settingsDefaults';
import { PROVIDER_CATALOG } from './providerCatalog';
import type { Conversation, ConversationMessage, MemoryEntry, ProviderConfig, ToolName, WorkbenchData, WorkbenchSettings, Workspace } from './types';

const STORAGE_KEY = 'devflow.workbench.v1';
const MAX_CONVERSATIONS = 100;
const MAX_WORKSPACES = 10;
const MAX_DRAFT_LENGTH = 20_000;
const MAX_STORAGE_LENGTH = 4_000_000;
const TOOL_NAMES: ToolName[] = ['list_files', 'read_file', 'search_text', 'apply_patch', 'execute_process', 'git_observe'];
const fileIds = new Set(FILE_ARTIFACTS.map(({ id }) => id));

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Invalid object');
  return value as Record<string, unknown>;
}

function text(value: unknown, max: number, allowEmpty = false): string {
  if (typeof value !== 'string' || value.length > max || (!allowEmpty && !value.trim()) || value.includes('\0')) {
    throw new Error('Invalid text');
  }
  return value;
}

function list<T>(value: unknown, max: number, parse: (item: unknown) => T): T[] {
  if (!Array.isArray(value) || value.length > max) throw new Error('Invalid list');
  return value.map(parse);
}

function uniqueIds(items: { id: string }[]) {
  if (new Set(items.map(({ id }) => id)).size !== items.length) throw new Error('Duplicate IDs');
}

function boolean(value: unknown): boolean {
  if (typeof value !== 'boolean') throw new Error('Invalid boolean');
  return value;
}

function integer(value: unknown, min: number, max: number): number {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < min || value > max) throw new Error('Invalid integer');
  return value;
}

function serviceAddress(value: unknown): string {
  const address = text(value, 2048).trim();
  const url = new URL(address);
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) throw new Error('Invalid service URL');
  return address;
}

function parseProvider(value: unknown): ProviderConfig {
  const provider = object(value);
  if (!['openai-compatible', 'anthropic', 'gemini'].includes(provider.protocol as string)) throw new Error('Invalid provider protocol');
  const credentialEnv = text(provider.credentialEnv, 128, true);
  if (credentialEnv && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(credentialEnv)) throw new Error('Invalid credential environment variable');
  const models = list(provider.models, 100, (model) => text(model, 120).trim());
  if (new Set(models).size !== models.length) throw new Error('Duplicate provider model');
  const credentialRef = provider.credentialRef === undefined ? undefined : text(provider.credentialRef, 128);
  if (credentialRef && !/^[0-9a-f-]{36}$/i.test(credentialRef)) throw new Error('Invalid credential reference');
  const providerType = provider.providerType as ProviderConfig['providerType'];
  if (providerType !== undefined && !Object.hasOwn(PROVIDER_CATALOG, providerType)) throw new Error('Invalid provider type');
  if (providerType && PROVIDER_CATALOG[providerType].protocol !== provider.protocol) throw new Error('Provider protocol mismatch');
  if (credentialRef && credentialEnv) throw new Error('Ambiguous credential source');
  // Explicitly copy non-secret fields; API keys never enter workbench persistence.
  return {
    id: text(provider.id, 128), name: text(provider.name, 120).trim(),
    protocol: provider.protocol as ProviderConfig['protocol'], baseUrl: serviceAddress(provider.baseUrl), credentialEnv,
    models, enabled: boolean(provider.enabled), ...(credentialRef ? { credentialRef } : {}), ...(providerType ? { providerType } : {}),
  };
}

function parseSettings(value: unknown, workspaceIds: Set<string>): WorkbenchSettings {
  const settings = object(value);
  const permission = settings.permission === 'read-only' ? 'deny' : settings.permission;
  if ((settings.theme !== 'light' && settings.theme !== 'dark' && settings.theme !== 'system')
    || (permission !== 'deny' && permission !== 'ask' && permission !== 'allow')
    || (settings.locale !== 'zh-CN' && settings.locale !== 'en')) {
    throw new Error('Invalid settings');
  }
  const providers = list(settings.providers === undefined ? DEFAULT_SETTINGS.providers : settings.providers, 20, parseProvider);
  uniqueIds(providers);
  const generationOptions = object(settings.generationOptions === undefined ? DEFAULT_SETTINGS.generationOptions : settings.generationOptions);
  const tools = object(settings.tools === undefined ? DEFAULT_SETTINGS.tools : settings.tools);
  const parsedTools = Object.fromEntries(TOOL_NAMES.map((name) => [name, boolean(tools[name])])) as Record<ToolName, boolean>;
  const terminal = object(settings.terminal === undefined ? DEFAULT_SETTINGS.terminal : settings.terminal);
  if (terminal.shell !== 'powershell' && terminal.shell !== 'cmd' && terminal.shell !== 'bash') throw new Error('Invalid terminal shell');
  const memory = object(settings.memory === undefined ? DEFAULT_SETTINGS.memory : settings.memory);
  const entries = list(memory.entries, 100, (item): MemoryEntry => {
    const entry = object(item);
    const workspaceId = text(entry.workspaceId, 128, true);
    if (workspaceId && !workspaceIds.has(workspaceId)) throw new Error('Unknown memory workspace');
    return {
      id: text(entry.id, 128), title: text(entry.title, 120).trim(), content: text(entry.content, 16_000),
      workspaceId, enabled: boolean(entry.enabled),
    };
  });
  uniqueIds(entries);
  let selectedProviderId = text(settings.selectedProviderId === undefined ? DEFAULT_SETTINGS.selectedProviderId : settings.selectedProviderId, 128, true);
  let modelName = text(settings.modelName, 120, true);
  if (selectedProviderId) {
    const provider = providers.find(({ id }) => id === selectedProviderId);
    if (!provider?.enabled || (modelName && !provider.models.includes(modelName))) {
      selectedProviderId = '';
      modelName = '';
    }
  }
  // A legacy model without a provider remains visible until the user configures a selection.
  return {
    locale: settings.locale,
    theme: settings.theme,
    permission, modelName, selectedProviderId,
    serviceUrl: serviceAddress(settings.serviceUrl),
    displayName: text(settings.displayName === undefined ? DEFAULT_SETTINGS.displayName : settings.displayName, 120, true).trim(),
    providers, tools: parsedTools,
    generationOptions: { thinking: boolean(generationOptions.thinking), streaming: boolean(generationOptions.streaming) },
    maxLoops: settings.maxLoops === undefined || settings.maxLoops === null ? null : integer(settings.maxLoops, 1, Number.MAX_SAFE_INTEGER),
    terminal: {
      shell: terminal.shell,
      timeoutSeconds: integer(terminal.timeoutSeconds, 1, 3600),
      maxOutputLines: integer(terminal.maxOutputLines, 100, 100_000),
    },
    memory: { enabled: boolean(memory.enabled), entries },
  };
}

function parseMessage(value: unknown): ConversationMessage {
  const message = object(value);
  if (message.role !== 'user' && message.role !== 'assistant') throw new Error('Invalid message role');
  const result: ConversationMessage = {
    id: text(message.id, 128),
    role: message.role,
    content: text(message.content, 20_000, true),
  };
  if (message.activity !== undefined) result.activity = list(message.activity, 50, (item) => text(item, 500));
  if (message.fileIds !== undefined) {
    result.fileIds = list(message.fileIds, FILE_ARTIFACTS.length, (item) => {
      const id = text(item, 128);
      if (!fileIds.has(id)) throw new Error('Unknown file');
      return id;
    });
    if (new Set(result.fileIds).size !== result.fileIds.length) throw new Error('Duplicate file');
  }
  if (message.preview !== undefined) {
    if (typeof message.preview !== 'boolean') throw new Error('Invalid preview');
    result.preview = message.preview;
  }
  return result;
}

function parseData(value: unknown): WorkbenchData {
  const data = object(value);
  if (data.version !== 1) throw new Error('Unsupported storage version');
  const workspaces = list(data.workspaces, MAX_WORKSPACES, (item): Workspace => {
    const workspace = object(item);
    return { id: text(workspace.id, 128), name: text(workspace.name, 100), path: text(workspace.path, 4096) };
  });
  uniqueIds(workspaces);
  const workspaceIds = new Set(workspaces.map(({ id }) => id));
  const conversations = list(data.conversations, MAX_CONVERSATIONS, (item): Conversation => {
    const conversation = object(item);
    const workspaceId = text(conversation.workspaceId, 128);
    if (!workspaceIds.has(workspaceId) || typeof conversation.archived !== 'boolean') throw new Error('Invalid conversation');
    if (typeof conversation.updatedAt !== 'number' || !Number.isSafeInteger(conversation.updatedAt) || conversation.updatedAt < 0) {
      throw new Error('Invalid update time');
    }
    const messages = list(conversation.messages, 100, parseMessage);
    uniqueIds(messages);
    return {
      id: text(conversation.id, 128), workspaceId,
      title: text(conversation.title, 120), updatedAt: conversation.updatedAt,
      archived: conversation.archived, draft: text(conversation.draft, MAX_DRAFT_LENGTH, true), messages,
    };
  });
  uniqueIds(conversations);
  const activeConversationId = text(data.activeConversationId, 128, true);
  if (activeConversationId
    ? !conversations.some(({ id, archived }) => id === activeConversationId && !archived)
    : conversations.some(({ archived }) => !archived)) throw new Error('Invalid active conversation');
  return { version: 1, workspaces, conversations, activeConversationId, settings: parseSettings(data.settings, workspaceIds) };
}

function loadData(): { data: WorkbenchData; storageError: string | null } {
  const fallback = (): WorkbenchData => ({ version: 1, workspaces: [], conversations: [], activeConversationId: '',
    settings: structuredClone(DEFAULT_SETTINGS) });
  if (typeof window === 'undefined') return { data: fallback(), storageError: null };
  let stored: string | null;
  try {
    stored = window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return { data: fallback(), storageError: '无法读取本地存储，当前更改将保留在本次会话中。' };
  }
  if (stored === null) return { data: fallback(), storageError: null };
  try {
    if (stored.length > MAX_STORAGE_LENGTH) throw new Error('Storage is too large');
    return { data: parseData(JSON.parse(stored) as unknown), storageError: null };
  } catch {
    return { data: fallback(), storageError: '本地会话数据格式无效，原记录已保留；当前更改不会覆盖它。' };
  }
}

export function useWorkbench() {
  const [loaded] = useState(loadData);
  const [data, setData] = useState(loaded.data);
  const [storageError, setStorageError] = useState(loaded.storageError);
  const current = useRef(data);
  const persisted = useRef(data);

  const persist = useCallback((reportError = true) => {
    if (loaded.storageError) return;
    if (persisted.current === current.current) return;
    try {
      const serialized = JSON.stringify(current.current);
      if (serialized.length > MAX_STORAGE_LENGTH) throw new Error('Storage is too large');
      window.localStorage.setItem(STORAGE_KEY, serialized);
      persisted.current = current.current;
      if (reportError) setStorageError(null);
    } catch {
      if (reportError) setStorageError('无法保存本地数据，当前更改仍保留在内存中；关闭页面后可能丢失。');
    }
  }, [loaded.storageError]);

  useEffect(() => {
    if (persisted.current === data) return;
    // Batch keystrokes, then flush pending changes when the page or component closes.
    const timer = window.setTimeout(persist, 250);
    return () => window.clearTimeout(timer);
  }, [data, persist]);

  useEffect(() => {
    const flush = () => persist(false);
    window.addEventListener('pagehide', flush);
    return () => {
      window.removeEventListener('pagehide', flush);
      flush();
    };
  }, [persist]);

  const commit = useCallback((update: (previous: WorkbenchData) => WorkbenchData) => {
    const next = update(current.current);
    current.current = next;
    setData(next);
  }, []);

  const changeConversation = useCallback((id: string, update: (conversation: Conversation) => Conversation) => {
    commit((previous) => {
      if (!previous.conversations.some((conversation) => conversation.id === id)) throw new Error('会话不存在。');
      return { ...previous, conversations: previous.conversations.map((conversation) => conversation.id === id ? update(conversation) : conversation) };
    });
  }, [commit]);

  const createConversation = useCallback((workspaceId?: string): string => {
    const previous = current.current;
    if (previous.conversations.length >= MAX_CONVERSATIONS) throw new Error('最多可保存 100 个会话。');
    const selectedWorkspaceId = workspaceId ?? previous.conversations.find(({ id }) => id === previous.activeConversationId)?.workspaceId ?? previous.workspaces[0]?.id;
    if (!selectedWorkspaceId || !previous.workspaces.some(({ id }) => id === selectedWorkspaceId)) throw new Error('工作区不存在。');
    const id = crypto.randomUUID();
    commit((state) => ({
      ...state, activeConversationId: id,
      conversations: [{ id, workspaceId: selectedWorkspaceId, title: state.settings.locale === 'en' ? 'New chat' : '新会话', updatedAt: Date.now(), archived: false, draft: '', messages: [] }, ...state.conversations],
    }));
    return id;
  }, [commit]);

  const selectConversation = useCallback((id: string) => {
    commit((previous) => {
      if (!previous.conversations.some((conversation) => conversation.id === id && !conversation.archived)) throw new Error('会话不存在或已归档。');
      return previous.activeConversationId === id ? previous : { ...previous, activeConversationId: id };
    });
  }, [commit]);

  const updateDraft = useCallback((id: string, draft: string) => {
    if (draft.length > MAX_DRAFT_LENGTH || draft.includes('\0')) throw new Error('草稿最多可输入 20000 个字符。');
    changeConversation(id, (conversation) => conversation.draft === draft ? conversation : { ...conversation, draft, updatedAt: Date.now() });
  }, [changeConversation]);

  const renameConversation = useCallback((id: string, title: string) => {
    const trimmed = title.trim();
    if (!trimmed || trimmed.length > 120 || trimmed.includes('\0')) throw new Error('会话名称需为 1 至 120 个字符。');
    changeConversation(id, (conversation) => ({ ...conversation, title: trimmed, updatedAt: Date.now() }));
  }, [changeConversation]);

  const archiveConversation = useCallback((id: string) => {
    commit((previous) => {
      if (!previous.conversations.some((conversation) => conversation.id === id)) throw new Error('会话不存在。');
      const conversations = previous.conversations.map((conversation) => conversation.id === id ? { ...conversation, archived: true } : conversation);
      const activeConversationId = previous.activeConversationId === id ? conversations.find((conversation) => !conversation.archived)?.id ?? '' : previous.activeConversationId;
      return { ...previous, conversations, activeConversationId };
    });
  }, [commit]);

  const restoreConversation = useCallback((id: string) => {
    commit((previous) => {
      if (!previous.conversations.some((conversation) => conversation.id === id)) throw new Error('会话不存在。');
      return {
        ...previous, activeConversationId: id,
        conversations: previous.conversations.map((conversation) => conversation.id === id ? { ...conversation, archived: false } : conversation),
      };
    });
  }, [commit]);

  const addWorkspace = useCallback((name: string, path: string): string => {
    const trimmedName = name.trim();
    const trimmedPath = path.trim();
    if (!trimmedName || trimmedName.length > 100 || trimmedName.includes('\0')) throw new Error('工作区名称需为 1 至 100 个字符。');
    if (!trimmedPath || trimmedPath.length > 4096 || trimmedPath.includes('\0')) throw new Error('工作区路径需为 1 至 4096 个字符。');
    if (current.current.workspaces.length >= MAX_WORKSPACES) throw new Error('最多可保存 10 个工作区。');
    if (current.current.conversations.length >= MAX_CONVERSATIONS) throw new Error('最多可保存 100 个会话。');
    const id = crypto.randomUUID();
    const conversationId = crypto.randomUUID();
    // Register the workspace and its first chat together, so a failed add leaves no partial project.
    commit((previous) => ({
      ...previous,
      workspaces: [...previous.workspaces, { id, name: trimmedName, path: trimmedPath }],
      conversations: [{ id: conversationId, workspaceId: id, title: previous.settings.locale === 'en' ? 'New chat' : '新会话', updatedAt: Date.now(), archived: false, draft: '', messages: [] }, ...previous.conversations],
      activeConversationId: conversationId,
    }));
    return id;
  }, [commit]);

  const updateSettings = useCallback((patch: Partial<WorkbenchSettings>) => {
    commit((previous) => {
      try {
        const merged = { ...previous.settings, ...patch };
        if (patch.selectedProviderId === '' && previous.settings.selectedProviderId) merged.modelName = '';
        return { ...previous, settings: parseSettings(merged, new Set(previous.workspaces.map(({ id }) => id))) };
      } catch {
        throw new Error('设置无效，请检查服务商、模型、工具、终端和记忆配置。');
      }
    });
    // Configuration changes can rotate credentials; persist them before retiring old references.
    persist();
  }, [commit, persist]);

  const activeConversation = data.conversations.find(({ id }) => id === data.activeConversationId);
  const activeWorkspace = data.workspaces.find(({ id }) => id === activeConversation?.workspaceId) ?? data.workspaces[0];

  return {
    data, activeConversation, activeWorkspace, storageError, createConversation, selectConversation,
    updateDraft, renameConversation, archiveConversation, restoreConversation, addWorkspace, updateSettings,
  };
}
