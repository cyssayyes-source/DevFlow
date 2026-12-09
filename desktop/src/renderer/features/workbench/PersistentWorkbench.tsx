import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { Archive, ArrowDown, ChevronFirst, ChevronLeft, ChevronRight, Folder, History, Home, PanelLeft, PanelRightOpen, Plus, RefreshCw, Search, Settings2, SquarePen, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { BackendLifecycleState } from '../../../shared/backendLifecycle';
import type { MessageView, RunStoreState } from '../../../shared/runProjection';
import type { SessionView, WorkspaceView } from '../../../shared/workbench';
import type { SettingsSection, WorkbenchSettings, Workspace } from './types';
import mark from '../../assets/devflow-mark.svg';
import { BackendStatus } from './BackendStatus';
import { AccountMenu } from './AccountMenu';
import { ConversationTimeline } from './ConversationTimeline';
import { ExecutionInspector } from './ExecutionInspector';
import { useConversationScroll } from './useConversationScroll';
import { RunObservationNotice } from './RunObservationNotice';
import { RunActionsPanel } from './RunActionsPanel';
import { RunRecoveryPanel } from './RunRecoveryPanel';
import { HumanInteractionPanel } from './HumanInteractionPanel';
import type { RunActionsModel } from './runActionsModel';
import type { HumanInteractionModel } from './humanInteractionModel';
import type { CreatedSend, GenerationSendModel } from './generationSendModel';
import { GenerationHistoryPanel, type HistoryRunSelection } from './GenerationHistoryPanel';
import { SettingsPage } from './SettingsPage';
import { SessionComposer } from './SessionComposer';
import type { GenerationConfigurationModel } from './generationConfigurationModel';
import { WorkspaceDialog } from './WorkspaceDialog';
import { WorkspaceValidationSettings } from './WorkspaceValidationSettings';
import { readSelectedSession } from './sessionRefresh';
import { WorkbenchPageModel, readSessionDrafts, serverDraftKey, updateSessionDraft, type SessionDraft, type WorkbenchPageState } from './workbenchModel';
import { readSourceSelections, selectableMessage, selectedMessage, sourceSelectionKey, sourceSelectionLimit,
  updateSourceSelection, type SelectedMessageSource, type SessionSources } from './sourceSelection';
import './PersistentWorkbench.css';

function PageControls<T extends { readonly id: string }>({ model, state, label }: {
  model: WorkbenchPageModel<T>; state: WorkbenchPageState<T>; label: string;
}) {
  const { t } = useTranslation();
  if (!state.previous && !state.next) return null;
  return <div className="wb-catalog-pages" aria-label={label}>
    <button className="wb-icon small" disabled={state.loading || state.page === 1} aria-label={t('返回第一页')} title={t('返回第一页')} onClick={() => void model.load('first')}><ChevronFirst size={15} /></button>
    <button className="wb-icon small" disabled={state.loading || !state.previous} aria-label={t('上一页')} title={t('上一页')} onClick={() => void model.load('previous')}><ChevronLeft size={15} /></button>
    <span>{t('第 {{page}} 页', { page: state.page })}</span>
    <button className="wb-icon small" disabled={state.loading || !state.next} aria-label={t('下一页')} title={t('下一页')} onClick={() => void model.load('next')}><ChevronRight size={15} /></button>
  </div>;
}

function readDraftState(): { entries: readonly SessionDraft[]; error: boolean } {
  try { return { entries: readSessionDrafts(localStorage.getItem(serverDraftKey)), error: false }; }
  catch { return { entries: [], error: true }; }
}

function readSourceState(): { entries: readonly SessionSources[]; error: boolean } {
  try { return { entries: readSourceSelections(localStorage.getItem(sourceSelectionKey)), error: false }; }
  catch { return { entries: [], error: true }; }
}
const noSources: readonly SelectedMessageSource[] = [];

export function PersistentWorkbench({ backend, commands, configuration, generation, settings, storageError, localWorkspaces, settingsSection, onSettings, onBack, onSaveSettings, onLocalHistory }: {
  backend: BackendLifecycleState; settings: WorkbenchSettings; localWorkspaces: Workspace[]; settingsSection: SettingsSection | null;
  commands: { actions: RunActionsModel; interactions: HumanInteractionModel } | null;
  configuration: GenerationConfigurationModel | null;
  generation: GenerationSendModel;
  storageError: string | null;
  onSettings: (section?: SettingsSection) => void; onBack: () => void;
  onSaveSettings: (settings: Partial<WorkbenchSettings>) => void; onLocalHistory: () => void;
}) {
  const { t } = useTranslation();
  const bridge = window.devflowDesktop!;
  const workspaceModel = useMemo(() => new WorkbenchPageModel<WorkspaceView>((query) => bridge.listWorkspaces(query)), [bridge]);
  const sessionModel = useMemo(() => new WorkbenchPageModel<SessionView>((query) => bridge.listSessions(query)), [bridge]);
  const generationHistory = generation.history;
  useSyncExternalStore(generation.subscribe, generation.revision);
  const [historyRun, setHistoryRun] = useState<HistoryRunSelection | null>(null);
  const [inspector, setInspector] = useState<{ state: RunStoreState | null } | null>(null);
  const workspacePage = useSyncExternalStore(workspaceModel.subscribe, workspaceModel.snapshot);
  const sessionPage = useSyncExternalStore(sessionModel.subscribe, sessionModel.snapshot);
  const [workspace, setWorkspace] = useState<WorkspaceView | null>(null);
  const [session, setSession] = useState<SessionView | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(() => window.innerWidth >= 760);
  const [dialog, setDialog] = useState<'workspace' | null>(null);
  const [validationWorkspace, setValidationWorkspace] = useState<WorkspaceView | null>(null);
  const [query, setQuery] = useState('');
  const [creating, setCreating] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [notice, setNotice] = useState('');
  const [drafts, setDrafts] = useState(readDraftState);
  const [draftError, setDraftError] = useState('');
  const [sourceState, setSourceState] = useState(readSourceState);
  const [sourceError, setSourceError] = useState('');
  const sourcesRef = useRef(sourceState);
  sourcesRef.current = sourceState;
  const [runState, setRunState] = useState<RunStoreState | null>(null);
  const [runError, setRunError] = useState('');
  const pending = useRef(false);
  const searchInput = useRef<HTMLInputElement>(null);
  const mounted = useRef(true);
  const ready = backend.phase === 'ready' && backend.capabilities.includes('workbench.read');
  const writable = ready && backend.capabilities.includes('workbench.create');
  const connected = !backend.backendExit && ['ready', 'reconciling'].includes(backend.phase);
  const canObserve = connected && ['run.observe', 'logical-observation.v1', 'logical-observation.v2'].some((capability) => backend.capabilities.includes(capability));
  const controlsDeclared = backend.capabilities.includes('run.control');
  const controlAvailable = connected && controlsDeclared;
  const recoveryAvailable = controlAvailable && backend.capabilities.includes('run.recover');
  const runId = historyRun?.sessionId === session?.id && historyRun?.workspaceId === session?.workspace_id
    ? historyRun?.runId : session?.current_run?.id;
  const sessionId = session?.id;
  const workspaceId = session?.workspace_id;
  const conversationScroll = useConversationScroll(JSON.stringify([workspaceId, sessionId]));
  useEffect(() => setInspector(null), [sessionId, workspaceId]);
  const historyAvailable = ready && backend.health === 'healthy' && !backend.backendExit
    && backend.capabilities.includes('desktop-generation.v2')
    && ['desktop-profiles.v2', 'desktop-profiles.v3'].some((capability) => backend.capabilities.includes(capability));
  useEffect(() => {
    generationHistory.available(historyAvailable);
    if (historyAvailable) void generationHistory.load();
    return () => generationHistory.cancel();
  }, [generationHistory, historyAvailable]);
  const selectedRunState = runState && runState.selection.runId === runId && runState.selection.sessionId === sessionId
    && runState.selection.workspaceId === workspaceId ? runState : null;
  const currentRun = session?.current_run && selectedRunState?.snapshot?.run.id === session.current_run.id && !selectedRunState.stale
    ? selectedRunState.snapshot.run : session?.current_run ?? null;
  const sources = sourceState.entries.find((entry) => entry.sessionId === sessionId)?.messages ?? noSources;
  const sourcesLocked = generation.busy || generation.block(settings.maxLoops) === 'GENERATION_RESOLVE_REQUIRED'
    || Boolean(sessionId && workspaceId && generation.pending(workspaceId, sessionId));
  const selectionKey = JSON.stringify([settings.selectedProviderId, settings.modelName, settings.providers, settings.generationOptions, settings.maxLoops, sources.map((item) => item.id)]);
  useLayoutEffect(() => {
    generation.select(sessionId && workspaceId ? { sessionId, workspaceId, selectionKey, currentRun,
      archived: session?.archived_at !== null, available: historyAvailable && !settingsSection && !sourceState.error } : null);
  }, [generation, sessionId, workspaceId, selectionKey, currentRun, session?.archived_at, historyAvailable, settingsSection, sourceState.error]);
  useLayoutEffect(() => () => generation.select(null), [generation]);
  const currentSelection = useRef({ sessionId, workspaceId });
  currentSelection.current = { sessionId, workspaceId };
  const selectionScope = useMemo(() => ({}), [sessionId, workspaceId, ready]);
  const currentScope = useRef(selectionScope);
  currentScope.current = selectionScope;
  const refreshRevision = useRef(0);
  const draftsRef = useRef(drafts);
  draftsRef.current = drafts;
  const draft = drafts.entries.find((entry) => entry.sessionId === sessionId)?.text ?? '';
  const workspaces = workspace && !workspacePage.items.some((item) => item.id === workspace.id) ? [workspace, ...workspacePage.items] : workspacePage.items;
  // The API pages all chats. Filtering that global page by project would hide valid chats.
  const pageSessions = sessionPage.items;
  const sessions = (session ? pageSessions.some((item) => item.id === session.id)
    ? pageSessions.map((item) => item.id === session.id ? session : item) : [session, ...pageSessions] : pageSessions)
    .filter((item) => item.title.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  const accountWorkspace = workspace ? { id: workspace.id, name: workspace.name, path: workspace.canonical_root } : undefined;

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; workspaceModel.cancel(); sessionModel.cancel(); };
  }, [workspaceModel, sessionModel]);
  useEffect(() => {
    if (ready) { void workspaceModel.load(); void sessionModel.load(); }
    else { workspaceModel.cancel(); sessionModel.cancel(); }
  }, [ready, workspaceModel, sessionModel]);
  useEffect(() => {
    setWorkspace((current) => current ? workspacePage.items.find((item) => item.id === current.id) ?? current : workspacePage.items[0] ?? null);
  }, [workspacePage.items]);
  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault(); setSidebarOpen(true); onBack();
        requestAnimationFrame(() => searchInput.current?.focus());
      }
      if (event.key === 'Escape' && window.innerWidth < 760) setSidebarOpen(false);
    };
    window.addEventListener('keydown', keydown);
    return () => window.removeEventListener('keydown', keydown);
  }, [onBack]);
  useEffect(() => {
    setRunState(null); setRunError('');
    if (!runId || !sessionId || !workspaceId || !canObserve) return;
    let active = true;
    try {
      const dispose = bridge.observeRun({ runId, sessionId, workspaceId }, (update) => {
        if (!active) return;
        if (update.kind === 'state') { setRunState(update.state); setRunError(''); }
        else {
          setRunError('任务记录暂不可用');
          setRunState((current) => current ? { ...current, stale: true, connection: 'blocked' } : null);
        }
      });
      return () => { active = false; dispose(); };
    } catch { setRunError('任务记录暂不可用'); }
    return () => { active = false; };
  }, [runId, sessionId, workspaceId, canObserve, bridge]);

  const refreshSession = useCallback(async () => {
    if (!ready || !sessionId || !workspaceId) return;
    const revision = ++refreshRevision.current;
    const current = () => mounted.current && currentScope.current === selectionScope && refreshRevision.current === revision;
    const result = await readSelectedSession((query) => bridge.listSessions(query), { sessionId, workspaceId }, current);
    if (!current()) return;
    if (result.ok) setSession(result.session);
    else setNotice('当前会话刷新失败，请重试。');
  }, [ready, sessionId, workspaceId, selectionScope, bridge]);
  useEffect(() => { void refreshSession(); }, [refreshSession]);
  const refresh = () => {
    if (ready) { setNotice(''); setUncertain(false); void workspaceModel.load(); void sessionModel.load(); void refreshSession(); }
  };
  const selectWorkspace = (value: WorkspaceView) => { setHistoryRun(null); setWorkspace(value); setSession(null); onBack(); };
  const selectSession = (value: SessionView) => {
    setHistoryRun(null);
    setSession((current) => current?.id === value.id && current.workspace_id === value.workspace_id ? current : value);
    setWorkspace(workspaces.find((item) => item.id === value.workspace_id) ?? null);
    onBack(); if (window.innerWidth < 760) setSidebarOpen(false);
  };
  const saveDraftFor = (targetSessionId: string, text: string) => {
    try {
      const original = draftsRef.current;
      const entries = updateSessionDraft(original.entries, targetSessionId, text);
      draftsRef.current = { ...original, entries }; setDrafts(draftsRef.current);
      if (original.error) { setDraftError('原草稿数据无法读取，当前草稿尚未保存。'); return; }
      try { localStorage.setItem(serverDraftKey, JSON.stringify(entries)); setDraftError(''); }
      catch { setDraftError('草稿保存失败，当前内容仅保留在此窗口。'); }
    } catch { setDraftError('草稿存储已满，请缩短草稿后重试。'); }
  };
  const saveDraft = (text: string) => { if (sessionId) saveDraftFor(sessionId, text); };
  const saveSourcesFor = (targetSessionId: string, messages: readonly SelectedMessageSource[]) => {
    if (sourcesRef.current.error) return;
    try {
      const entries = updateSourceSelection(sourcesRef.current.entries, targetSessionId, messages);
      sourcesRef.current = { entries, error: false }; setSourceState(sourcesRef.current);
      try { localStorage.setItem(sourceSelectionKey, JSON.stringify(entries)); setSourceError(''); }
      catch { setSourceError('上下文选择保存失败，当前选择仅保留在此窗口。'); }
    } catch { setSourceError('上下文选择已达上限，请移除部分消息。'); }
  };
  const sourceEditBlocked = () => generation.busy || sourcesRef.current.error
    || generation.block(settings.maxLoops) === 'GENERATION_RESOLVE_REQUIRED'
    || Boolean(sessionId && workspaceId && generation.pending(workspaceId, sessionId));
  const removeSource = (id: string | null) => {
    if (!sessionId || sourceEditBlocked()) return;
    const original = sourcesRef.current.entries.find((entry) => entry.sessionId === sessionId)?.messages ?? noSources;
    saveSourcesFor(sessionId, id === null ? [] : original.filter((item) => item.id !== id));
  };
  const toggleSource = (message: MessageView, state: RunStoreState | null = selectedRunState) => {
    if (!sessionId || sourceEditBlocked()) return;
    const original = sourcesRef.current.entries.find((entry) => entry.sessionId === sessionId)?.messages ?? noSources;
    if (original.some((item) => item.id === message.id)) { removeSource(message.id); return; }
    if (!selectableMessage(message, state)) return;
    if (original.length >= sourceSelectionLimit) { setSourceError('上下文选择已达上限，请移除部分消息。'); return; }
    saveSourcesFor(sessionId, [...original, selectedMessage(message)]);
  };
  const acceptCreated = (result: CreatedSend | null) => {
    if (!result || !mounted.current || currentSelection.current.sessionId !== result.sessionId
      || currentSelection.current.workspaceId !== result.workspaceId) return;
    setHistoryRun(result);
    if (result.text !== null && draftsRef.current.entries.find((entry) => entry.sessionId === result.sessionId)?.text === result.text) saveDraftFor(result.sessionId, '');
    const currentSources = sourcesRef.current.entries.find((entry) => entry.sessionId === result.sessionId)?.messages ?? noSources;
    if (result.sourceMessageIds !== null && JSON.stringify(currentSources.map((item) => item.id)) === JSON.stringify(result.sourceMessageIds))
      saveSourcesFor(result.sessionId, []);
    sessionModel.cancel();
    void refreshSession();
  };
  const createSession = async () => {
    if (!workspace) { setDialog('workspace'); return; }
    if (!writable || pending.current || uncertain) return;
    const targetWorkspace = workspace;
    pending.current = true; setCreating(true); setNotice('');
    try {
      const result = await bridge.createSession({ requestId: crypto.randomUUID(), workspaceId: targetWorkspace.id, title: t('新会话') });
      if (!mounted.current) return;
      if (result.outcome === 'accepted') {
        setWorkspace(targetWorkspace); setSession(result.value); setQuery(''); onBack();
        if (window.innerWidth < 760) setSidebarOpen(false);
        void sessionModel.load();
      }
      else {
        const unknown = result.outcome === 'unknown';
        setUncertain(unknown);
        setNotice(unknown ? '会话创建结果待核实。请刷新列表并自行选择，不能仅凭同名确认结果。' : '会话未创建，请核对服务状态后重试。');
      }
    } catch {
      if (mounted.current) {
        setUncertain(true);
        setNotice('会话创建结果待核实。请刷新列表并自行选择，不能仅凭同名确认结果。');
      }
    } finally { pending.current = false; if (mounted.current) setCreating(false); }
  };
  const listError = workspacePage.error || sessionPage.error;
  return <div className={`wb-shell wb-persistent ${sidebarOpen ? 'has-sidebar' : ''} ${inspector ? 'has-inspector' : ''}`} data-testid="persistent-workbench">
    <nav className="wb-rail" aria-label={t('主导航')}>
      <button className={`wb-rail-button ${!settingsSection ? 'active' : ''}`} title={t('工作台')} aria-label={t('工作台')} onClick={() => { onBack(); setSidebarOpen(true); }}><Home size={19} /></button>
      <button className="wb-rail-button" title={t('本地历史')} aria-label={t('本地历史')} onClick={onLocalHistory}><History size={18} /></button>
      <div className="wb-rail-spacer" />
      <button className={`wb-rail-button ${settingsSection ? 'active' : ''}`} title={t('设置')} aria-label={t('设置')} onClick={() => onSettings()}><Settings2 size={18} /></button>
      <AccountMenu settings={settings} workspace={accountWorkspace} workspaceCount={workspaces.length} onManageProviders={() => onSettings('providers')} onProfile={() => onSettings('general')} />
    </nav>
    {settingsSection && <SettingsPage settings={settings} persistenceError={storageError} workspaces={localWorkspaces} section={settingsSection} onSectionChange={onSettings} onBack={onBack} onSave={onSaveSettings} />}
    <div className="wb-workspace-view" hidden={Boolean(settingsSection)}>
      {sidebarOpen && <><button className="wb-mobile-backdrop" aria-label={t('关闭导航')} onClick={() => setSidebarOpen(false)} />
        <aside className="wb-sidebar" aria-label={t('项目与聊天')}>
          <div className="wb-brand"><img src={mark} alt="" /><span>DevFlow</span><button className="wb-icon" disabled={!ready || workspacePage.loading || sessionPage.loading} aria-label={t('刷新列表')} title={t('刷新列表')} onClick={refresh}><RefreshCw size={17} /></button><button className="wb-icon wb-mobile-sidebar-close" aria-label={t('关闭导航')} title={t('关闭导航')} onClick={() => setSidebarOpen(false)}><X size={17} /></button></div>
          <button className="wb-new-chat" disabled={!writable || creating || uncertain} onClick={() => void createSession()}><SquarePen size={16} />{t(creating ? '正在创建' : '新会话')}<Plus size={15} /></button>
          <div className="wb-session-search"><Search size={15} /><input ref={searchInput} type="search" aria-label={t('搜索当前列表')} placeholder={t('搜索聊天')} value={query} onChange={(event) => setQuery(event.target.value)} /></div>
          <div className="wb-sidebar-scroll">
            <div className="wb-section-heading"><span>{t('项目')}</span><button className="wb-icon small" disabled={!writable} title={t('添加工作区')} aria-label={t('添加工作区')} onClick={() => setDialog('workspace')}><Plus size={15} /></button></div>
            <div className="wb-projects">{workspaces.map((item) => <div key={item.id} className={`wb-project ${workspace?.id === item.id ? 'selected' : ''}`}><button aria-current={workspace?.id === item.id ? 'true' : undefined} title={item.canonical_root} onClick={() => selectWorkspace(item)}><Folder size={15} /><span>{item.name}</span></button></div>)}</div>
            {!workspaces.length && <p className="wb-sidebar-empty">{t(workspacePage.loading ? '正在读取记录' : '暂无项目')}</p>}
            <PageControls model={workspaceModel} state={workspacePage} label={t('工作区分页')} />
            <div className="wb-section-heading recent"><span>{t('全部聊天')}</span></div>
            <div className="wb-chat-list">{sessions.map((item) => <button key={item.id} data-session-id={item.id} className={`wb-chat-item ${item.id === session?.id ? 'selected' : ''}`} onClick={() => selectSession(item)} title={item.title} aria-label={item.title} aria-current={item.id === session?.id ? 'true' : undefined}><span className="wb-chat-title"><span>{item.title}</span><small>{workspaces.find((project) => project.id === item.workspace_id)?.name ?? t('项目')}</small></span>{item.archived_at && <Archive size={13} aria-label={t('归档会话')} />}{drafts.entries.some((entry) => entry.sessionId === item.id) && <span className="wb-draft-dot" title={t('有草稿')} />}</button>)}</div>
            {!sessions.length && <p className="wb-sidebar-empty">{t(sessionPage.loading ? '正在读取记录' : query ? '当前列表没有匹配的聊天' : '暂无聊天')}</p>}
            <PageControls model={sessionModel} state={sessionPage} label={t('会话分页')} />
          </div>
          <div className="wb-sidebar-footer"><Folder size={13} /><span title={workspace?.canonical_root}>{workspace?.canonical_root ?? t('未选择工作区')}</span></div>
        </aside></>}
      <main className="wb-main">
        <header className="wb-chat-header"><button className="wb-icon" title={t('切换侧栏')} aria-label={t('切换侧栏')} aria-expanded={sidebarOpen} onClick={() => setSidebarOpen(!sidebarOpen)}><PanelLeft size={17} /></button><Folder size={15} className="wb-header-folder" /><h1>{session?.title ?? workspace?.name ?? t('工作台')}</h1>{workspace && backend.capabilities.includes('workspace-validation.v1') && <button className="wb-icon" title={t('工作区验收')} aria-label={t('工作区验收')} disabled={!ready} onClick={() => setValidationWorkspace(workspace)}><Settings2 size={17} /></button>}{session && <button type="button" className="wb-icon" title={t('任务详情')} aria-label={t('任务详情')} aria-expanded={Boolean(inspector)} onClick={() => setInspector(inspector ? null : { state: selectedRunState })}><PanelRightOpen size={17} /></button>}<BackendStatus state={backend} /></header>
        {storageError && <div className="wb-storage-error" role="alert">{t(storageError)}</div>}
        {(listError || notice) && <div className="wb-catalog-alert" role="alert"><span>{t(notice || (listError === 'INVALID_WORKBENCH_CURSOR' ? '列表已过期，请刷新。' : '列表读取失败，请刷新。'))}</span><button className="wb-icon small" disabled={!ready} title={t('刷新列表')} aria-label={t('刷新列表')} onClick={refresh}><RefreshCw size={15} /></button></div>}
        <div ref={conversationScroll.scroll} className="wb-conversation-scroll">
          {session ? <div className="wb-server-session">
            <div className="wb-session-meta"><span>{session.archived_at ? t('归档会话') : t('会话')}</span><time dateTime={session.created_at}>{new Intl.DateTimeFormat(settings.locale, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(session.created_at))}</time></div>
            <ConversationTimeline key={`${session.workspace_id}:${session.id}`} bridge={bridge}
              workspaceId={session.workspace_id} sessionId={session.id} state={selectedRunState} generation={generation} available={ready}
              onInspect={(state) => setInspector({ state })}
              sourceSelection={historyAvailable && !session.archived_at && !sourceState.error
                ? { ids: sources.map((item) => item.id), disabled: sourcesLocked, toggle: toggleSource } : undefined} />
            {runId ? <>{runError && <p className="wb-error" role="alert">{t(runError)}</p>}
              <RunObservationNotice key={`observation-${runId}`} state={selectedRunState} available={canObserve} bridge={bridge} />
              {controlsDeclared && commands && <>
                <RunActionsPanel state={selectedRunState} model={commands.actions} controlAvailable={controlAvailable} recoveryAvailable={recoveryAvailable} showGuidance={false} />
                <RunRecoveryPanel state={selectedRunState} model={commands.actions} controlAvailable={recoveryAvailable} />
              </>}
              </> : null}
          </div> : <div className="wb-conversation is-empty"><div className="wb-empty-state"><img src={mark} alt="" /><h2>{t(workspace ? '开始新的任务' : '添加工作区')}</h2>{workspace && <><span><Folder size={14} />{workspace.name}</span><button className="wb-button" disabled={!writable || creating || uncertain} onClick={() => void createSession()}><SquarePen size={15} />{t('新会话')}</button></>}{!workspace && <button className="wb-button" disabled={!writable} onClick={() => setDialog('workspace')}><Plus size={15} />{t('添加工作区')}</button>}</div></div>}
        </div>
        {conversationScroll.hasNewContent && <button type="button" className="conversation-new-content wb-button" onClick={conversationScroll.showLatest}><ArrowDown size={14} />{t('有新内容')}</button>}
        {session && <div className="wb-composer-wrap">
          {(sourceState.error || sourceError) && <div className="wb-error" role="alert">
            {t(sourceState.error ? '上下文选择无法读取，请清空选择后重试。' : sourceError)}
            {sourceState.error && <button type="button" className="wb-button" onClick={() => {
              try { localStorage.removeItem(sourceSelectionKey); sourcesRef.current = { entries: [], error: false };
                setSourceState(sourcesRef.current); setSourceError(''); }
              catch { setSourceError('上下文选择保存失败，当前选择仅保留在此窗口。'); }
            }}>{t('清空选择')}</button>}
          </div>}
          {runId && controlsDeclared && commands && <div className="wb-composer-interactions">
            <HumanInteractionPanel state={selectedRunState} model={commands.interactions} controlAvailable={controlAvailable} />
          </div>}
          <SessionComposer sessionId={session.id} workspaceId={session.workspace_id} draft={draft} onDraft={saveDraft} settings={settings}
            generation={generation} onCreated={acceptCreated}
            sources={sources} sourcesLocked={sourcesLocked} onRemoveSource={removeSource}
            onSettingsChange={onSaveSettings}
            configuration={configuration} configurationAvailable={historyAvailable && !settingsSection}
            onManageProviders={() => onSettings('providers')} state={selectedRunState} actions={commands?.actions ?? null}
            controlAvailable={controlAvailable} ready={ready} error={draftError || (drafts.error ? '原草稿数据无法读取，当前草稿尚未保存。' : '')} />
        </div>}
      </main>
      {inspector && session && <ExecutionInspector state={inspector.state?.selection.runId === runId || !inspector.state ? selectedRunState : inspector.state}
        snapshotOnly={Boolean(inspector.state && inspector.state.selection.runId !== runId)}
        artifactsAvailable={ready && inspector.state?.selection.runId === runId && backend.capabilities.includes('artifacts.read')}
        validationAvailable={ready && inspector.state?.selection.runId === runId && backend.capabilities.includes('validation.read')} onClose={() => setInspector(null)}>
        <GenerationHistoryPanel model={generationHistory} workspaceId={session.workspace_id} sessionId={session.id}
          selectedRunId={runId} currentRunId={session.current_run?.id} onCurrentRun={() => setInspector({ state: selectedRunState })}
          />
      </ExecutionInspector>}
    </div>
    {validationWorkspace && <WorkspaceValidationSettings key={validationWorkspace.id} workspaceId={validationWorkspace.id} workspaceName={validationWorkspace.name} bridge={bridge} onClose={() => setValidationWorkspace(null)} />}
    {dialog === 'workspace' && <WorkspaceDialog onClose={() => setDialog(null)} onRegister={async (name, selectionId) => {
      const result = await bridge.createWorkspace({ requestId: crypto.randomUUID(), name, selectionId });
      if (mounted.current) {
        if (result.outcome === 'accepted') { setWorkspace(result.value); setSession(null); void workspaceModel.load(); }
        else if (result.outcome === 'unknown') setNotice('工作区创建结果待核实。列表中的既有目录不代表本次创建成功。');
      }
      return result;
    }} />}
  </div>;
}
