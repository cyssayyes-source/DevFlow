import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Archive, ArrowUpRight, Check, ChevronDown, ChevronRight, Copy, FileCode2, Folder, Globe2, Home, MessageSquare, MoreHorizontal, PanelLeft, PanelRight, Pencil, Plus, Search, Settings2, SquarePen, X } from 'lucide-react';
import mark from '../../assets/devflow-mark.svg';
import { useWorkbench } from './useWorkbench';
import { FILE_ARTIFACTS } from './fixtures';
import type { Conversation, FileArtifact, SettingsSection } from './types';
import { Composer } from './Composer';
import { Modal } from './Modal';
import { WorkspaceDialog } from './WorkspaceDialog';
import { SettingsPage } from './SettingsPage';
import { AccountMenu } from './AccountMenu';
import { navigateSettings, navigateWorkbench, readSettingsSection } from './settingsNavigation';
import { ResourcesPanel } from './ResourcesPanel';
import { BackendStatus } from './BackendStatus';
import { PersistentWorkbench } from './PersistentWorkbench';
import { RunActionsModel } from './runActionsModel';
import { HumanInteractionModel } from './humanInteractionModel';
import { GenerationConfigurationModel } from './generationConfigurationModel';
import { GenerationSendModel } from './generationSendModel';
import { GenerationHistoryModel } from './generationHistoryModel';
import type { BackendLifecycleState } from '../../../shared/backendLifecycle';
import './Workbench.css';

type Dialog = 'search' | 'workspace' | 'rename' | null;

export function Workbench() {
  const { t, i18n } = useTranslation();
  const store = useWorkbench();
  const { data, activeConversation: conversation, activeWorkspace: workspace } = store;
  const [dialog, setDialog] = useState<Dialog>(null);
  const [backend, setBackend] = useState<BackendLifecycleState | null>(null);
  const bridge = window.devflowDesktop;
  const commands = useMemo(() => bridge ? { actions: new RunActionsModel(bridge), interactions: new HumanInteractionModel(bridge) } : null, [bridge]);
  const configuration = useMemo(() => bridge ? new GenerationConfigurationModel(bridge) : null, [bridge]);
  const generation = useMemo(() => bridge && configuration ? new GenerationSendModel(bridge, configuration, new GenerationHistoryModel(bridge)) : null, [bridge, configuration]);
  const [persistentAvailable, setPersistentAvailable] = useState(false);
  const [localHistory, setLocalHistory] = useState(false);
  const [settingsSection, setSettingsSection] = useState(readSettingsSection);
  const [sidebarOpen, setSidebarOpen] = useState(() => window.innerWidth >= 760);
  const [resourcesOpen, setResourcesOpen] = useState(false);
  const [selectedFile, setSelectedFile] = useState<FileArtifact | null>(null);
  const [archivedView, setArchivedView] = useState(false);
  const [projectsOpen, setProjectsOpen] = useState(true);
  const [recentOpen, setRecentOpen] = useState(true);
  const [query, setQuery] = useState('');
  const [sendError, setSendError] = useState('');
  const [notice, setNotice] = useState('');
  const [formError, setFormError] = useState('');
  const [attachments, setAttachments] = useState<Record<string, FileArtifact[]>>({});
  const [copied, setCopied] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const scrollArea = useRef<HTMLDivElement>(null);
  const menu = useRef<HTMLDetailsElement>(null);
  const activeAttachments = attachments[conversation?.id ?? ''] ?? [];
  const currentFiles = useMemo(() => {
    const ids = new Set(conversation?.messages.flatMap((message) => message.fileIds ?? []));
    return [...FILE_ARTIFACTS.filter((file) => ids.has(file.id)), ...activeAttachments];
  }, [conversation, activeAttachments]);
  const chats = data.conversations.filter((chat) => chat.archived === archivedView).sort((a, b) => b.updatedAt - a.updatedAt);
  const searchResults = data.conversations.filter((chat) => !chat.archived && `${chat.title} ${chat.draft} ${chat.messages.map((message) => message.content).join(' ')}`.toLocaleLowerCase().includes(query.toLocaleLowerCase()));

  useEffect(() => {
    const bridge = window.devflowDesktop;
    if (!bridge?.listWorkspaces || !bridge.listSessions) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const refresh = async () => {
      try {
        const value = await bridge.getBackendStatus();
        if (!stopped) {
          setBackend(value);
          if (value.capabilities.includes('workbench.read')) setPersistentAvailable(true);
        }
      } catch { /* The status badge reports channel failure; keep the user's current view. */ }
      if (!stopped) timer = setTimeout(() => { void refresh(); }, 2000);
    };
    void refresh();
    return () => { stopped = true; clearTimeout(timer); };
  }, []);

  useEffect(() => {
    void i18n.changeLanguage(data.settings.locale);
    document.documentElement.lang = data.settings.locale;
  }, [data.settings.locale, i18n]);

  useEffect(() => {
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const apply = () => { document.documentElement.dataset.theme = data.settings.theme === 'system' ? media.matches ? 'dark' : 'light' : data.settings.theme; };
    apply();
    media.addEventListener('change', apply);
    return () => media.removeEventListener('change', apply);
  }, [data.settings.theme]);

  useEffect(() => {
    const update = () => { setSettingsSection(readSettingsSection()); setDialog(null); };
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);

  useEffect(() => {
    setSendError('');
    setSelectedFile(null);
    scrollArea.current?.scrollTo({ top: 0 });
  }, [conversation?.id]);

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(''), 3500);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(null), 1800);
    return () => window.clearTimeout(timer);
  }, [copied]);

  useEffect(() => {
    if (persistentAvailable && !localHistory) return;
    const keydown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault(); setDialog('search'); setQuery('');
      }
      if (event.key === 'Escape') {
        if (menu.current) menu.current.open = false;
        if (window.innerWidth < 760) { setSidebarOpen(false); setResourcesOpen(false); }
      }
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [persistentAvailable, localHistory]);

  const safely = (operation: () => void) => { try { operation(); } catch (error) { setNotice(error instanceof Error ? error.message : '操作失败，请重试。'); } };
  const openDialog = (value: Dialog) => { setFormError(''); setDialog(value); if (menu.current) menu.current.open = false; };
  const openSettings = (section: SettingsSection = 'general') => { setDialog(null); navigateSettings(section); };
  const select = (chat: Conversation) => safely(() => {
    if (chat.archived) store.restoreConversation(chat.id); else store.selectConversation(chat.id);
    setArchivedView(false); setDialog(null);
    navigateWorkbench();
    if (window.innerWidth < 760) setSidebarOpen(false);
  });
  const newChat = (workspaceId = workspace?.id) => safely(() => {
    if (!workspaceId) { openDialog('workspace'); return; }
    store.createConversation(workspaceId); setArchivedView(false);
    navigateWorkbench();
    if (window.innerWidth < 760) setSidebarOpen(false);
  });
  const openFile = (file: FileArtifact) => { setSelectedFile(file); setResourcesOpen(true); if (window.innerWidth < 760) setSidebarOpen(false); };
  const copyMessage = async (id: string, content: string) => {
    try { await navigator.clipboard.writeText(content); setCopied(id); }
    catch { setNotice('复制失败，请手动选择文本。'); }
  };
  const attachFiles = async (files: FileList | null) => {
    if (!files || !conversation) return;
    const id = conversation.id;
    try {
      if (files.length + activeAttachments.length > 5) throw new Error('每个会话最多添加 5 个文件。');
      const selected = Array.from(files);
      if (selected.some((file) => file.size > 512 * 1024)) throw new Error('单个文件不能超过 512 KB。');
      const languages: Record<string, string> = { ts: 'typescript', tsx: 'typescript', js: 'javascript', jsx: 'javascript', py: 'python', json: 'json', md: 'markdown', css: 'css', html: 'xml' };
      const additions = await Promise.all(selected.map(async (file) => ({ id: crypto.randomUUID(), path: file.name, language: languages[file.name.split('.').at(-1) ?? ''] ?? 'text', content: await file.text() })));
      if (additions.some((file) => file.content.includes('\0'))) throw new Error('请选择文本或代码文件。');
      setAttachments((previous) => ({ ...previous, [id]: [...(previous[id] ?? []), ...additions].slice(0, 5) }));
    } catch (error) { setNotice(error instanceof Error ? error.message : '文件读取失败。'); }
    finally { if (fileInput.current) fileInput.current.value = ''; }
  };

  if (persistentAvailable && !localHistory && backend && generation) return <PersistentWorkbench backend={backend} settings={data.settings} storageError={store.storageError}
    commands={commands} configuration={configuration} generation={generation}
    localWorkspaces={data.workspaces} settingsSection={settingsSection} onSettings={openSettings} onBack={navigateWorkbench}
    onSaveSettings={store.updateSettings} onLocalHistory={() => { if (navigateWorkbench()) setLocalHistory(true); }} />;

  return <div className={`wb-shell ${sidebarOpen ? 'has-sidebar' : ''} ${resourcesOpen ? 'has-resources' : ''} ${selectedFile ? 'has-file' : ''}`}>
    <nav className="wb-rail" aria-label={t('主导航')}>
      {persistentAvailable && <button className="wb-rail-button" title={t('已登记工作区')} aria-label={t('已登记工作区')} onClick={() => { if (navigateWorkbench()) setLocalHistory(false); }}><Folder size={19} /></button>}
      <button className={`wb-rail-button ${!settingsSection && !archivedView ? 'active' : ''}`} title={t('工作台')} aria-label={t('工作台')} onClick={() => { navigateWorkbench(); setArchivedView(false); setSidebarOpen(true); }}><Home size={19} /></button>
      <button className={`wb-rail-button ${!settingsSection && archivedView ? 'active' : ''}`} title={t('归档会话')} aria-label={t('归档会话')} onClick={() => { navigateWorkbench(); setArchivedView(true); setSidebarOpen(true); }}><Archive size={18} /></button>
      <div className="wb-rail-spacer" />
      <button className={`wb-rail-button ${settingsSection ? 'active' : ''}`} title={t('设置')} aria-label={t('设置')} onClick={() => openSettings()}><Settings2 size={18} /></button>
      <AccountMenu settings={data.settings} workspace={workspace} workspaceCount={data.workspaces.length} onManageProviders={() => openSettings('providers')} onProfile={() => openSettings('general')} />
    </nav>
    {settingsSection && <SettingsPage settings={data.settings} persistenceError={store.storageError} workspaces={data.workspaces} section={settingsSection} onSectionChange={navigateSettings} onBack={navigateWorkbench} onSave={store.updateSettings} />}
    <div className="wb-workspace-view" hidden={Boolean(settingsSection)}>
    {sidebarOpen && <>
      <button className="wb-mobile-backdrop" aria-label={t('关闭导航')} onClick={() => setSidebarOpen(false)} />
      <aside className="wb-sidebar" aria-label={t('会话导航')}>
        <div className="wb-brand"><img src={mark} alt="" /><span>DevFlow</span><button className="wb-icon" aria-label={t('搜索会话')} title={t('搜索会话')} onClick={() => { setQuery(''); openDialog('search'); }}><Search size={17} /></button></div>
        {!localHistory && <button className="wb-new-chat" onClick={() => newChat()}><SquarePen size={16} />{t('新会话')}<Plus size={15} /></button>}
        <div className="wb-sidebar-scroll">
          <div className="wb-section-heading"><button onClick={() => setProjectsOpen(!projectsOpen)} aria-expanded={projectsOpen}>{t('项目')}{projectsOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}</button>{!localHistory && <button className="wb-icon small" aria-label={t('添加工作区')} title={t('添加工作区')} onClick={() => openDialog('workspace')}><Plus size={15} /></button>}</div>
          {projectsOpen && <div className="wb-projects">{data.workspaces.map((project) => <div key={project.id} className={`wb-project ${project.id === workspace?.id ? 'selected' : ''}`}><button title={project.path} onClick={() => {
            const existing = data.conversations.find((chat) => chat.workspaceId === project.id && !chat.archived);
            if (existing) select(existing); else if (!localHistory) newChat(project.id);
          }}><Folder size={15} /><span>{project.name}</span></button>{!localHistory && <button className="wb-icon small" title={t('在 {{name}} 中新建会话', { name: project.name })} aria-label={t('在 {{name}} 中新建会话', { name: project.name })} onClick={() => newChat(project.id)}><Plus size={14} /></button>}</div>)}</div>}
          <div className="wb-section-heading recent"><button onClick={() => setRecentOpen(!recentOpen)} aria-expanded={recentOpen}>{t(archivedView ? '归档会话' : '最近会话')}{recentOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}</button><span>{chats.length}</span></div>
          {recentOpen && <div className="wb-chat-list">{chats.length ? chats.map((chat) => <button key={chat.id} className={`wb-chat-item ${chat.id === conversation?.id && !archivedView ? 'selected' : ''}`} onClick={() => select(chat)} title={chat.title}><span>{chat.title}</span>{chat.draft && <span className="wb-draft-dot" title={t('有草稿')} />}{chat.archived && <Archive size={13} />}</button>) : <p className="wb-sidebar-empty">{t(archivedView ? '暂无归档会话' : '暂无会话')}</p>}</div>}
        </div>
        <div className="wb-sidebar-footer"><Folder size={13} /><span title={workspace?.path}>{workspace?.path ?? t('未选择工作区')}</span></div>
      </aside>
    </>}

    <main className="wb-main">
      <header className="wb-chat-header"><button className="wb-icon" title={t('切换侧栏')} aria-label={t('切换侧栏')} aria-expanded={sidebarOpen} onClick={() => setSidebarOpen(!sidebarOpen)}><PanelLeft size={17} /></button><Folder size={15} className="wb-header-folder" /><h1>{conversation?.title ?? t('新会话')}</h1>
        <span className="wb-local-history-label">{t('本地历史')}</span>
        <BackendStatus />
        <div className="wb-header-actions"><details className="wb-menu" ref={menu}><summary className="wb-icon" title={t('会话操作')} aria-label={t('会话操作')}><MoreHorizontal size={19} /></summary><div className="wb-menu-items"><button disabled={!conversation} onClick={() => openDialog('rename')}><Pencil size={14} />{t('重命名')}</button><button disabled={!conversation} onClick={() => safely(() => { if (conversation) store.archiveConversation(conversation.id); if (menu.current) menu.current.open = false; })}><Archive size={14} />{t('归档会话')}</button></div></details><button className={`wb-icon ${resourcesOpen ? 'active' : ''}`} aria-label={t('切换资源面板')} title={t('切换资源面板')} aria-expanded={resourcesOpen} onClick={() => setResourcesOpen(!resourcesOpen)}><PanelRight size={17} /></button></div>
      </header>
      {store.storageError && <div className="wb-storage-error" role="alert">{t(store.storageError)}</div>}
      <div className="wb-conversation-scroll" ref={scrollArea}>
        <div className={`wb-conversation ${!conversation?.messages.length ? 'is-empty' : ''}`}>
          {conversation?.messages.length ? <>
            <div className="wb-conversation-date">{new Intl.DateTimeFormat(data.settings.locale, { month: 'long', day: 'numeric' }).format(conversation.updatedAt)}<span>{t('历史记录')}</span></div>
            {conversation.messages.map((message) => message.role === 'user' ? <div className="wb-user-message" key={message.id}><p>{message.content}</p></div> : <article className="wb-assistant-message" key={message.id}>
              <div className="wb-assistant-name"><img src={mark} alt="" /><span>DevFlow</span></div>
              {message.activity && <details className="wb-activity"><summary>{t('查看工作记录')}<ChevronRight size={13} /></summary><ul>{message.activity.map((step) => <li key={step}><Check size={13} />{step}</li>)}</ul></details>}
              <div className="wb-prose">{message.content.split('\n\n').map((paragraph, index) => <p key={index}>{paragraph}</p>)}</div>
              {message.preview && <a className="wb-preview-output" href="/?view=splash" target="_blank" rel="noreferrer"><span className="wb-output-icon"><Globe2 size={22} /></span><span><strong>{t('启动动画')}</strong><small>DevFlow Splash</small></span><span className="wb-output-open">{t('打开')}<ArrowUpRight size={15} /></span></a>}
              {!!message.fileIds?.length && <div className="wb-file-output"><header><FileCode2 size={17} /><strong>{t('相关文件')}</strong><span>{message.fileIds.length}</span><button onClick={() => { setSelectedFile(null); setResourcesOpen(true); }}>{t('查看全部')}<ChevronRight size={13} /></button></header><ul>{message.fileIds.map((id) => { const file = FILE_ARTIFACTS.find((item) => item.id === id); return file && <li key={id}><button onClick={() => openFile(file)}><FileCode2 size={14} /><span>{file.path.replace('desktop/src/renderer/', '')}</span><ArrowUpRight size={13} /></button></li>; })}</ul></div>}
              <div className="wb-message-actions"><button className="wb-icon small" title={t(copied === message.id ? '已复制' : '复制答复')} aria-label={t(copied === message.id ? '已复制' : '复制答复')} onClick={() => void copyMessage(message.id, message.content)}>{copied === message.id ? <Check size={14} /> : <Copy size={14} />}</button></div>
            </article>)}
          </> : <div className="wb-empty-state"><img src={mark} alt="" /><h2>{t(workspace ? '从这里开始' : '添加工作区')}</h2>{workspace ? <span><Folder size={14} />{workspace.name}</span> : <button className="wb-button" onClick={() => openDialog('workspace')}><Plus size={15} />{t('添加工作区')}</button>}</div>}
        </div>
      </div>
      {workspace && !localHistory && <div className="wb-composer-wrap"><Composer key={conversation?.id ?? 'empty'} draft={conversation?.draft ?? ''} onChange={(value) => safely(() => { if (conversation) store.updateDraft(conversation.id, value); else { const id = store.createConversation(workspace.id); store.updateDraft(id, value); } setSendError(''); })} onSubmit={() => setSendError('任务服务未连接，草稿已保留。')} onAttach={() => { if (!conversation) { newChat(); } fileInput.current?.click(); }} attachments={activeAttachments} onRemove={(id) => setAttachments((previous) => ({ ...previous, [conversation?.id ?? '']: activeAttachments.filter((file) => file.id !== id) }))} settings={data.settings} onSettings={() => openSettings('general')} onManageProviders={() => openSettings('providers')} onSettingsChange={(patch) => safely(() => store.updateSettings(patch))} error={sendError ? t(sendError) : ''} /></div>}
      {localHistory && <div className="wb-history-footer">{t('本地历史')}<button className="wb-button" onClick={() => { setLocalHistory(false); navigateWorkbench(); }}>{t('返回工作台')}</button></div>}
    </main>

    {resourcesOpen && <div className="wb-resources"><ResourcesPanel files={currentFiles} preview={Boolean(conversation?.messages.some((message) => message.preview))} selectedFile={selectedFile} onSelectFile={setSelectedFile} onClose={() => setResourcesOpen(false)} /></div>}
    </div>
    <input ref={fileInput} type="file" multiple accept=".ts,.tsx,.js,.jsx,.py,.go,.rs,.c,.cpp,.java,.md,.txt,.json,.css,.html" hidden onChange={(event) => void attachFiles(event.target.files)} />
    {notice && <div className="wb-toast" role="status">{t(notice)}<button className="wb-icon small" aria-label={t('关闭')} onClick={() => setNotice('')}><X size={14} /></button></div>}

    {dialog === 'search' && <Modal title={t('搜索会话')} onClose={() => setDialog(null)} className="wb-search-dialog"><div className="wb-search-input"><Search size={18} /><input autoFocus value={query} onChange={(event) => setQuery(event.target.value)} placeholder={t('搜索标题或对话内容')} aria-label={t('搜索标题或对话内容')} /></div><div className="wb-search-results">{searchResults.length ? searchResults.map((chat) => <button key={chat.id} onClick={() => select(chat)}><MessageSquare size={16} /><span><strong>{chat.title}</strong><small>{data.workspaces.find((project) => project.id === chat.workspaceId)?.name}</small></span><ArrowUpRight size={14} /></button>) : <p>{t('没有找到相关会话')}</p>}</div></Modal>}
    {dialog === 'workspace' && <WorkspaceDialog onClose={() => setDialog(null)} onAdd={(name, path) => { store.addWorkspace(name, path); if (window.innerWidth < 760) setSidebarOpen(false); }} />}
    {dialog === 'rename' && conversation && <Modal title={t('重命名会话')} onClose={() => setDialog(null)}><form className="wb-dialog-form" onSubmit={(event) => {
      event.preventDefault(); try { store.renameConversation(conversation.id, String(new FormData(event.currentTarget).get('title'))); setDialog(null); }
      catch (error) { setFormError(error instanceof Error ? error.message : '操作失败，请重试。'); }
    }}><label htmlFor="chat-title">{t('会话名称')}</label><input name="title" id="chat-title" defaultValue={conversation.title} required maxLength={120} autoFocus />{formError && <p role="alert" className="wb-error">{t(formError)}</p>}<footer><button type="button" className="wb-button" onClick={() => setDialog(null)}>{t('取消')}</button><button type="submit" className="wb-button primary">{t('保存')}</button></footer></form></Modal>}
  </div>;
}
