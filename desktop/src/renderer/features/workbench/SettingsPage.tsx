import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, Brain, Check, ChevronRight, Globe2, Laptop, LoaderCircle, Moon, Pencil, PlugZap, Plus, Settings2, Sun, Terminal, Trash2, Unplug, Wrench } from 'lucide-react';
import { Modal } from './Modal';
import type { MemoryEntry, ProviderConfig, SettingsSection, ToolName, WorkbenchSettings, Workspace } from './types';
import type { ProviderConnectionResult } from '../../../shared/providerConnection';
import './SettingsPage.css';

export interface SettingsPageProps {
  settings: WorkbenchSettings;
  persistenceError?: string | null;
  workspaces: Workspace[];
  section: SettingsSection;
  onSectionChange: (section: SettingsSection) => void;
  onSave: (patch: Partial<WorkbenchSettings>) => void;
  onBack: () => void;
}

const SECTIONS = [
  { id: 'general', label: '通用', Icon: Settings2 },
  { id: 'providers', label: '供应商', Icon: Globe2 },
  { id: 'tools', label: '工具', Icon: Wrench },
  { id: 'terminal', label: '终端', Icon: Terminal },
  { id: 'memory', label: '记忆', Icon: Brain },
] as const;

const TOOLS: { id: ToolName; label: string; description: string }[] = [
  { id: 'list_files', label: '列出文件', description: '查看工作区目录与文件列表' },
  { id: 'read_file', label: '读取文件', description: '读取工作区文件内容' },
  { id: 'search_text', label: '搜索文本', description: '检索工作区中的文本内容' },
  { id: 'apply_patch', label: '应用补丁', description: '修改工作区中的文件' },
  { id: 'execute_process', label: '执行进程', description: '运行命令、构建与测试' },
  { id: 'git_observe', label: '查看 Git', description: '读取 Git 状态与文件差异' },
];

const PROVIDER_TEMPLATES = {
  custom: { name: '', protocol: 'openai-compatible', baseUrl: '', credentialEnv: '' },
  openai: { name: 'OpenAI', protocol: 'openai-compatible', baseUrl: 'https://api.openai.com/v1', credentialEnv: 'OPENAI_API_KEY' },
  anthropic: { name: 'Anthropic', protocol: 'anthropic', baseUrl: 'https://api.anthropic.com', credentialEnv: 'ANTHROPIC_API_KEY' },
  deepseek: { name: 'DeepSeek', protocol: 'openai-compatible', baseUrl: 'https://api.deepseek.com', credentialEnv: 'DEEPSEEK_API_KEY' },
} as const;

type GeneralSettings = Pick<WorkbenchSettings, 'displayName' | 'locale' | 'theme' | 'serviceUrl'>;
type EditorState = { kind: 'provider'; value: ProviderConfig; isNew: boolean } | { kind: 'memory'; value: MemoryEntry; isNew: boolean } | null;
type DeleteState = { kind: 'provider'; value: ProviderConfig } | { kind: 'memory'; value: MemoryEntry } | null;

function generalValues(settings: WorkbenchSettings): GeneralSettings {
  return { displayName: settings.displayName, locale: settings.locale, theme: settings.theme, serviceUrl: settings.serviceUrl };
}

function validUrl(value: string) {
  const url = new URL(value.trim());
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) throw new Error('请输入有效的 HTTP 或 HTTPS 服务地址。');
  return url.toString().replace(/\/$/, '');
}

export function SettingsPage({ settings, persistenceError, workspaces, section, onSectionChange, onSave, onBack }: SettingsPageProps) {
  const { t } = useTranslation();
  const [general, setGeneral] = useState(() => generalValues(settings));
  const [tools, setTools] = useState(settings.tools);
  const [terminal, setTerminal] = useState({ shell: settings.terminal.shell, timeout: String(settings.terminal.timeoutSeconds), lines: String(settings.terminal.maxOutputLines) });
  const [editor, setEditor] = useState<EditorState>(null);
  const [deletion, setDeletion] = useState<DeleteState>(null);
  const [feedback, setFeedback] = useState<{ text: string; error: boolean } | null>(null);
  const toolsFingerprint = JSON.stringify(settings.tools);

  useEffect(() => { setGeneral(generalValues(settings)); }, [settings.displayName, settings.locale, settings.theme, settings.serviceUrl]);
  useEffect(() => { setTools(settings.tools); }, [toolsFingerprint]);
  useEffect(() => {
    setTerminal({ shell: settings.terminal.shell, timeout: String(settings.terminal.timeoutSeconds), lines: String(settings.terminal.maxOutputLines) });
  }, [settings.terminal.shell, settings.terminal.timeoutSeconds, settings.terminal.maxOutputLines]);
  useEffect(() => { setFeedback(null); setEditor(null); setDeletion(null); }, [section]);

  const save = (patch: Partial<WorkbenchSettings>) => {
    try {
      onSave(patch);
      setFeedback({ text: persistenceError ? '设置仅保留在本次会话中' : '设置已保存', error: Boolean(persistenceError) });
      return true;
    } catch (error) {
      setFeedback({ text: error instanceof Error ? error.message : '操作失败，请重试。', error: true });
      return false;
    }
  };

  const saveProviders = (providers: ProviderConfig[]) => {
    const selected = providers.find((provider) => provider.id === settings.selectedProviderId && provider.enabled && provider.models.includes(settings.modelName));
    return save({ providers, ...(!selected && settings.selectedProviderId ? { selectedProviderId: '', modelName: '' } : {}) });
  };

  const submitGeneral = (event: FormEvent) => {
    event.preventDefault();
    try { save({ ...general, displayName: general.displayName.trim(), serviceUrl: validUrl(general.serviceUrl) }); }
    catch { setFeedback({ text: '请输入有效的 HTTP 或 HTTPS 服务地址。', error: true }); }
  };

  const submitTerminal = (event: FormEvent) => {
    event.preventDefault();
    const timeoutSeconds = Number(terminal.timeout);
    const maxOutputLines = Number(terminal.lines);
    if (!Number.isInteger(timeoutSeconds) || timeoutSeconds < 1 || timeoutSeconds > 3600 || !Number.isInteger(maxOutputLines) || maxOutputLines < 100 || maxOutputLines > 100000) {
      setFeedback({ text: '请检查终端超时与输出行数范围。', error: true });
      return;
    }
    save({ terminal: { shell: terminal.shell, timeoutSeconds, maxOutputLines } });
  };

  const feedbackNode = feedback && <p className={`settings-feedback ${feedback.error ? 'is-error' : ''}`} role={feedback.error ? 'alert' : 'status'}>{!feedback.error && <Check size={14} />}{t(feedback.text)}</p>;
  const activeSection = SECTIONS.find(({ id }) => id === section)!;

  return <main className="wb-settings-page">
    <header className="settings-page-header"><button className="settings-back" onClick={onBack}><ArrowLeft size={17} /><span>{t('返回工作台')}</span></button><h1>{t('设置')}</h1></header>
    <div className="settings-page-layout">
      <nav className="settings-navigation" aria-label={t('设置分类')}>
        {SECTIONS.map(({ id, label, Icon }) => <button key={id} className={section === id ? 'selected' : ''} aria-current={section === id ? 'page' : undefined} onClick={() => onSectionChange(id)}><Icon size={17} /><span>{t(label)}</span><ChevronRight size={13} /></button>)}
      </nav>
      <div className="settings-page-scroll">
        <div className="settings-page-content">
          {persistenceError && <p className="settings-feedback is-error" role="alert">{t(persistenceError)}</p>}
          <div className="settings-section-title"><h2>{t(activeSection.label)}</h2><span className="settings-service-status"><Unplug size={13} />{t('配置服务未连接')}</span></div>

          {section === 'general' && <form onSubmit={submitGeneral} className="settings-form">
            <section className="settings-group"><h3>{t('基本信息')}</h3><div className="settings-field"><label htmlFor="settings-display-name">{t('显示名称')}</label><input id="settings-display-name" value={general.displayName} maxLength={120} placeholder={t('本地用户')} onChange={(event) => setGeneral({ ...general, displayName: event.target.value })} /></div></section>
            <section className="settings-group"><h3>{t('外观与语言')}</h3><div className="settings-field"><span id="settings-theme-label">{t('主题')}</span><div className="settings-theme-options" aria-labelledby="settings-theme-label">
              {([{ value: 'light', label: '浅色', Icon: Sun }, { value: 'dark', label: '深色', Icon: Moon }, { value: 'system', label: '跟随系统', Icon: Laptop }] as const).map(({ value, label, Icon }) => <button key={value} type="button" className={general.theme === value ? 'selected' : ''} aria-pressed={general.theme === value} onClick={() => setGeneral({ ...general, theme: value })}><Icon size={16} />{t(label)}</button>)}
            </div></div><div className="settings-field"><label htmlFor="settings-locale">{t('界面语言')}</label><select id="settings-locale" value={general.locale} onChange={(event) => setGeneral({ ...general, locale: event.target.value as WorkbenchSettings['locale'] })}><option value="zh-CN">简体中文</option><option value="en">English</option></select></div></section>
            <section className="settings-group"><h3>{t('本地服务')}</h3><div className="settings-field"><label htmlFor="settings-service-url">{t('服务地址')}</label><input id="settings-service-url" type="url" required maxLength={2048} spellCheck={false} value={general.serviceUrl} onChange={(event) => setGeneral({ ...general, serviceUrl: event.target.value })} /></div></section>
            <div className="settings-save-row">{feedbackNode}<button className="wb-button primary" type="submit">{t('保存设置')}</button></div>
          </form>}

          {section === 'providers' && <>
            <div className="settings-list-toolbar"><span>{t('{{count}} 个供应商', { count: settings.providers.length })}</span><button className="wb-button" disabled={settings.providers.length >= 20} onClick={() => setEditor({ kind: 'provider', isNew: true, value: { id: crypto.randomUUID(), ...PROVIDER_TEMPLATES.custom, models: [], enabled: true } })}><Plus size={15} />{t('添加供应商')}</button></div>
            <div className="settings-item-list">
              {settings.providers.map((provider) => <div className="settings-list-row" key={provider.id}><div className="settings-provider-symbol"><Globe2 size={19} /></div><div className="settings-list-description"><strong>{provider.name}</strong><span className="settings-monospace">{provider.baseUrl}</span><small>{t('{{count}} 个模型', { count: provider.models.length })}</small></div><div className="settings-row-actions"><label className="settings-toggle" title={t(provider.enabled ? '已启用' : '已停用')}><input type="checkbox" aria-label={t('启用 {{name}}', { name: provider.name })} checked={provider.enabled} onChange={(event) => saveProviders(settings.providers.map((item) => item.id === provider.id ? { ...item, enabled: event.target.checked } : item))} /><span /></label><button className="wb-icon" title={t('编辑 {{name}}', { name: provider.name })} aria-label={t('编辑 {{name}}', { name: provider.name })} onClick={() => setEditor({ kind: 'provider', value: provider, isNew: false })}><Pencil size={15} /></button><button className="wb-icon" title={t('删除 {{name}}', { name: provider.name })} aria-label={t('删除 {{name}}', { name: provider.name })} onClick={() => setDeletion({ kind: 'provider', value: provider })}><Trash2 size={15} /></button></div></div>)}
              {!settings.providers.length && <div className="settings-empty"><Globe2 size={24} /><span>{t('暂无供应商')}</span></div>}
            </div>{feedbackNode}
          </>}

          {section === 'tools' && <form onSubmit={(event) => { event.preventDefault(); save({ tools }); }} className="settings-form">
            <div className="settings-tool-list">{TOOLS.map((tool) => <label className="settings-tool-row" key={tool.id}><span className="settings-list-description"><strong>{t(tool.label)}</strong><span>{t(tool.description)}</span><code>{tool.id}</code></span><span className="settings-toggle"><input type="checkbox" aria-label={t(tool.label)} checked={tools[tool.id]} onChange={(event) => setTools({ ...tools, [tool.id]: event.target.checked })} /><span /></span></label>)}</div>
            <div className="settings-save-row">{feedbackNode}<button className="wb-button primary" type="submit">{t('保存设置')}</button></div>
          </form>}

          {section === 'terminal' && <form onSubmit={submitTerminal} className="settings-form">
            <section className="settings-group"><h3>{t('执行环境')}</h3><div className="settings-field"><label htmlFor="settings-shell">{t('默认终端')}</label><select id="settings-shell" value={terminal.shell} onChange={(event) => setTerminal({ ...terminal, shell: event.target.value as WorkbenchSettings['terminal']['shell'] })}><option value="powershell">PowerShell</option><option value="cmd">Command Prompt</option><option value="bash">Bash</option></select></div></section>
            <section className="settings-group"><h3>{t('运行限制')}</h3><div className="settings-field"><label htmlFor="settings-timeout">{t('命令超时（秒）')}</label><input id="settings-timeout" type="number" min={1} max={3600} step={1} required value={terminal.timeout} onChange={(event) => setTerminal({ ...terminal, timeout: event.target.value })} /></div><div className="settings-field"><label htmlFor="settings-output">{t('最大输出行数')}</label><input id="settings-output" type="number" min={100} max={100000} step={1} required value={terminal.lines} onChange={(event) => setTerminal({ ...terminal, lines: event.target.value })} /></div></section>
            <div className="settings-save-row">{feedbackNode}<button className="wb-button primary" type="submit">{t('保存设置')}</button></div>
          </form>}

          {section === 'memory' && <>
            <label className="settings-memory-switch"><span><strong>{t('启用记忆')}</strong><small>{t('保留跨会话的项目约定与偏好')}</small></span><span className="settings-toggle"><input type="checkbox" checked={settings.memory.enabled} onChange={(event) => save({ memory: { ...settings.memory, enabled: event.target.checked } })} aria-label={t('启用记忆')} /><span /></span></label>
            <div className="settings-list-toolbar"><span>{t('{{count}} 条记忆', { count: settings.memory.entries.length })}</span><button className="wb-button" disabled={settings.memory.entries.length >= 100} onClick={() => setEditor({ kind: 'memory', isNew: true, value: { id: crypto.randomUUID(), title: '', content: '', workspaceId: '', enabled: true } })}><Plus size={15} />{t('添加记忆')}</button></div>
            <div className="settings-item-list">{settings.memory.entries.map((entry) => <div className="settings-list-row settings-memory-row" key={entry.id}><div className="settings-list-description"><strong>{entry.title}</strong><span className="settings-memory-content">{entry.content}</span><small>{entry.workspaceId ? workspaces.find((workspace) => workspace.id === entry.workspaceId)?.name : t('所有工作区')}</small></div><div className="settings-row-actions"><label className="settings-toggle" title={t(entry.enabled ? '已启用' : '已停用')}><input type="checkbox" aria-label={t('启用 {{name}}', { name: entry.title })} checked={entry.enabled} onChange={(event) => save({ memory: { ...settings.memory, entries: settings.memory.entries.map((item) => item.id === entry.id ? { ...item, enabled: event.target.checked } : item) } })} /><span /></label><button className="wb-icon" title={t('编辑 {{name}}', { name: entry.title })} aria-label={t('编辑 {{name}}', { name: entry.title })} onClick={() => setEditor({ kind: 'memory', value: entry, isNew: false })}><Pencil size={15} /></button><button className="wb-icon" title={t('删除 {{name}}', { name: entry.title })} aria-label={t('删除 {{name}}', { name: entry.title })} onClick={() => setDeletion({ kind: 'memory', value: entry })}><Trash2 size={15} /></button></div></div>)}{!settings.memory.entries.length && <div className="settings-empty"><Brain size={24} /><span>{t('暂无记忆')}</span></div>}</div>{feedbackNode}
          </>}
        </div>
      </div>
    </div>

    {editor?.kind === 'provider' && <ProviderEditor provider={editor.value} isNew={editor.isNew} onClose={() => setEditor(null)} onSave={(provider) => {
      const providers = editor.isNew ? [...settings.providers, provider] : settings.providers.map((item) => item.id === provider.id ? provider : item);
      onSave({ providers, ...(!providers.some((item) => item.id === settings.selectedProviderId && item.enabled && item.models.includes(settings.modelName)) && settings.selectedProviderId ? { selectedProviderId: '', modelName: '' } : {}) });
      setEditor(null); setFeedback({ text: '设置已保存', error: false });
    }} />}
    {editor?.kind === 'memory' && <MemoryEditor entry={editor.value} workspaces={workspaces} isNew={editor.isNew} onClose={() => setEditor(null)} onSave={(entry) => {
      onSave({ memory: { ...settings.memory, entries: editor.isNew ? [...settings.memory.entries, entry] : settings.memory.entries.map((item) => item.id === entry.id ? entry : item) } });
      setEditor(null); setFeedback({ text: '设置已保存', error: false });
    }} />}
    {deletion && <Modal title={t(deletion.kind === 'provider' ? '删除供应商' : '删除记忆')} onClose={() => setDeletion(null)} className="settings-editor-modal"><p className="settings-delete-name">{deletion.kind === 'provider' ? deletion.value.name : deletion.value.title}</p><footer><button className="wb-button" onClick={() => setDeletion(null)}>{t('取消')}</button><button className="wb-button settings-danger-button" onClick={() => {
      const succeeded = deletion.kind === 'provider' ? saveProviders(settings.providers.filter((provider) => provider.id !== deletion.value.id)) : save({ memory: { ...settings.memory, entries: settings.memory.entries.filter((entry) => entry.id !== deletion.value.id) } });
      if (succeeded) setDeletion(null);
    }}>{t('删除')}</button></footer>{feedback?.error && feedbackNode}</Modal>}
  </main>;
}

const CONNECTION_ERRORS: Record<Extract<ProviderConnectionResult, { ok: false }>['code'], string> = {
  invalid_config: '请检查 API 地址、接口协议和凭据环境变量名称。',
  binding_invalid: '连接授权已失效，请重新测试。',
  confirmation_pending: '请先关闭正在等待确认的系统窗口。',
  missing_credential: '未找到环境变量 {{name}}，请设置后重新启动桌面客户端。',
  insecure_url: '携带凭据的远程连接须使用 HTTPS；本机服务可使用 HTTP。',
  auth: '鉴权失败，请检查凭据是否正确。',
  forbidden: '访问被拒绝，请检查凭据权限或供应商访问限制。',
  not_found: '未找到模型列表接口，请检查 API 地址和接口协议。',
  rate_limited: '请求过于频繁或额度不足，请稍后重试并检查供应商账户。',
  timeout: '连接超时，请检查地址或网络后重试。',
  network: '连接失败，请检查网络、代理和证书设置。',
  invalid_response: '响应不是有效的模型列表，请检查 API 地址和接口协议。',
  http_error: '供应商返回 HTTP {{status}}，请稍后重试。',
  cancelled: '连接测试已取消。',
};

function ProviderEditor({ provider, isNew, onSave, onClose }: { provider: ProviderConfig; isNew: boolean; onSave: (provider: ProviderConfig) => void; onClose: () => void }) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(provider);
  const [modelsText, setModelsText] = useState(provider.models.join('\n'));
  const [template, setTemplate] = useState<keyof typeof PROVIDER_TEMPLATES>('custom');
  const [error, setError] = useState('');
  const [testing, setTesting] = useState(false);
  const [connection, setConnection] = useState<ProviderConnectionResult | 'desktop_required' | null>(null);
  const testVersion = useRef(0);
  useEffect(() => {
    setConnection(null);
    setTesting(false);
    return () => {
      // Discard stale replies and release the request when configuration changes or the editor closes.
      testVersion.current += 1;
      void window.devflowDesktop?.cancelProviderConnection().catch(() => {});
    };
  }, [draft.protocol, draft.baseUrl, draft.credentialEnv]);
  const testConnection = async () => {
    const bridge = window.devflowDesktop;
    if (!bridge) { setConnection('desktop_required'); return; }
    const version = ++testVersion.current;
    setTesting(true);
    setConnection(null);
    try {
      const binding = await bridge.prepareProviderConnection({ protocol: draft.protocol, baseUrl: draft.baseUrl.trim(), credentialEnv: draft.credentialEnv.trim() });
      if (version !== testVersion.current) return;
      const result = binding.ok ? await bridge.testProviderConnection(binding.bindingId) : binding;
      if (version === testVersion.current) setConnection(result);
    } catch {
      if (version === testVersion.current) setConnection({ ok: false, code: 'network' });
    } finally {
      if (version === testVersion.current) setTesting(false);
    }
  };
  const connectionFailed = connection === 'desktop_required' || (connection !== null && !connection.ok);
  return <Modal title={t(isNew ? '添加供应商' : '编辑供应商')} onClose={onClose} className="settings-editor-modal">
    <form onSubmit={(event) => {
      event.preventDefault();
      try {
        const models = [...new Set(modelsText.split(/\r?\n/).map((model) => model.trim()).filter(Boolean))];
        if (models.length > 100 || models.some((model) => model.length > 120)) throw new Error('最多添加 100 个模型，单个名称不超过 120 个字符。');
        const credentialEnv = draft.credentialEnv.trim();
        if (credentialEnv && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(credentialEnv)) throw new Error('请输入有效的环境变量名称。');
        if (!draft.name.trim()) throw new Error('请输入供应商名称。');
        let baseUrl: string;
        try { baseUrl = validUrl(draft.baseUrl); } catch { throw new Error('请输入有效的 HTTP 或 HTTPS 服务地址。'); }
        onSave({ ...draft, name: draft.name.trim(), baseUrl, credentialEnv, models });
      } catch (caught) { setError(caught instanceof Error ? caught.message : '操作失败，请重试。'); }
    }}>
      {isNew && <><label htmlFor="provider-template">{t('供应商模板')}</label><select id="provider-template" value={template} onChange={(event) => {
        const next = event.target.value as keyof typeof PROVIDER_TEMPLATES;
        setTemplate(next); setDraft({ ...draft, ...PROVIDER_TEMPLATES[next] });
      }}><option value="custom">{t('自定义')}</option><option value="openai">OpenAI</option><option value="anthropic">Anthropic</option><option value="deepseek">DeepSeek</option></select></>}
      <label htmlFor="provider-name">{t('供应商名称')}</label><input id="provider-name" required maxLength={120} value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} />
      <label htmlFor="provider-protocol">{t('接口协议')}</label><select id="provider-protocol" value={draft.protocol} onChange={(event) => setDraft({ ...draft, protocol: event.target.value as ProviderConfig['protocol'] })}><option value="openai-compatible">OpenAI Compatible</option><option value="anthropic">Anthropic</option></select>
      <label htmlFor="provider-url">{t('API 地址')}</label><input id="provider-url" type="url" required maxLength={2048} value={draft.baseUrl} spellCheck={false} placeholder="https://api.example.com/v1" onChange={(event) => setDraft({ ...draft, baseUrl: event.target.value })} />
      <label htmlFor="provider-credential">{t('凭据环境变量')}</label><input id="provider-credential" maxLength={128} pattern="[A-Za-z_][A-Za-z0-9_]*" value={draft.credentialEnv} spellCheck={false} placeholder="PROVIDER_API_KEY" onChange={(event) => setDraft({ ...draft, credentialEnv: event.target.value })} />
      <label htmlFor="provider-models">{t('模型列表（每行一个）')}</label><textarea id="provider-models" rows={4} maxLength={13000} spellCheck={false} value={modelsText} onChange={(event) => setModelsText(event.target.value)} />
      <label className="settings-inline-checkbox"><input type="checkbox" checked={draft.enabled} onChange={(event) => setDraft({ ...draft, enabled: event.target.checked })} />{t('启用供应商')}</label>
      {error && <p className="wb-error" role="alert">{t(error)}</p>}
      {connection && <p className={`settings-feedback ${connectionFailed ? 'is-error' : ''}`} role={connectionFailed ? 'alert' : 'status'}>
        {connection === 'desktop_required' ? t('请在 DevFlow 桌面版中测试供应商连接。') : connection.ok
          ? <><Check size={14} />{t('连接成功 · {{latency}} ms · {{count}} 个模型', { latency: connection.latencyMs, count: connection.modelCount })}</>
          : t(CONNECTION_ERRORS[connection.code], { name: draft.credentialEnv.trim(), status: connection.status })}
      </p>}
      <footer><button type="button" className="wb-button settings-test-connection" disabled={testing} onClick={() => { void testConnection(); }}>{testing ? <LoaderCircle size={15} className="settings-test-spinner" /> : <PlugZap size={15} />}{t(testing ? '正在测试…' : '测试连接')}</button><button type="button" className="wb-button" onClick={onClose}>{t('取消')}</button><button type="submit" className="wb-button primary">{t('保存')}</button></footer>
    </form>
  </Modal>;
}

function MemoryEditor({ entry, workspaces, isNew, onSave, onClose }: { entry: MemoryEntry; workspaces: Workspace[]; isNew: boolean; onSave: (entry: MemoryEntry) => void; onClose: () => void }) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(entry);
  const [error, setError] = useState('');
  return <Modal title={t(isNew ? '添加记忆' : '编辑记忆')} onClose={onClose} className="settings-editor-modal"><form onSubmit={(event) => {
    event.preventDefault();
    try {
      if (!draft.title.trim() || !draft.content.trim()) throw new Error('请填写记忆标题和内容。');
      onSave({ ...draft, title: draft.title.trim(), content: draft.content.trim() });
    } catch (caught) { setError(caught instanceof Error ? caught.message : '操作失败，请重试。'); }
  }}>
    <label htmlFor="memory-title">{t('记忆标题')}</label><input id="memory-title" required maxLength={120} value={draft.title} autoFocus onChange={(event) => setDraft({ ...draft, title: event.target.value })} />
    <label htmlFor="memory-workspace">{t('适用范围')}</label><select id="memory-workspace" value={draft.workspaceId} onChange={(event) => setDraft({ ...draft, workspaceId: event.target.value })}><option value="">{t('所有工作区')}</option>{workspaces.map((workspace) => <option key={workspace.id} value={workspace.id}>{workspace.name}</option>)}</select>
    <label htmlFor="memory-content">{t('记忆内容')}</label><textarea id="memory-content" rows={7} required maxLength={16000} value={draft.content} onChange={(event) => setDraft({ ...draft, content: event.target.value })} />
    <label className="settings-inline-checkbox"><input type="checkbox" checked={draft.enabled} onChange={(event) => setDraft({ ...draft, enabled: event.target.checked })} />{t('启用此条记忆')}</label>
    {error && <p className="wb-error" role="alert">{t(error)}</p>}
    <footer><button className="wb-button" type="button" onClick={onClose}>{t('取消')}</button><button className="wb-button primary" type="submit">{t('保存')}</button></footer>
  </form></Modal>;
}
