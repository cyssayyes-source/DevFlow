import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Eye, EyeOff, LoaderCircle, PlugZap, Plus, RefreshCw, X } from 'lucide-react';
import type { ProviderConnectionResult, ProviderConnectionRequest } from '../../../shared/providerConnection';
import { Modal } from './Modal';
import { PROVIDER_CATALOG, providerType, retireProviderCredential } from './providerCatalog';
import type { ProviderConfig } from './types';

const CONNECTION_ERRORS: Record<Extract<ProviderConnectionResult, { ok: false }>['code'], string> = {
  invalid_config: '请检查 API 地址、模型和凭据。',
  binding_invalid: '连接授权已失效，请重新测试。',
  confirmation_pending: '请先关闭正在等待确认的系统窗口。',
  missing_credential: '未找到环境变量 {{name}}，请设置后重新启动桌面客户端。',
  credential_storage: '无法读取或保存加密凭据，请重新填写 API Key 并重试。',
  insecure_url: '携带凭据的远程连接须使用 HTTPS；本机服务可使用 HTTP。',
  auth: '鉴权失败，请检查凭据是否正确。',
  forbidden: '访问被拒绝，请检查凭据权限或供应商访问限制。',
  not_found: '接口或模型不存在，请检查 API 地址和模型名称。',
  rate_limited: '请求过于频繁或额度不足，请稍后重试并检查供应商账户。',
  timeout: '连接超时，请检查地址或网络后重试。',
  network: '连接失败，请检查网络、代理和证书设置。',
  invalid_response: '供应商响应格式不正确，请检查 API 地址和接口协议。',
  http_error: '供应商返回 HTTP {{status}}，请稍后重试。',
  cancelled: '连接测试已取消。',
};

export function ProviderEditor({ provider, isNew, onSave, onClose }: {
  provider: ProviderConfig; isNew: boolean; onSave: (provider: ProviderConfig) => void; onClose: () => void;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(provider);
  const [source, setSource] = useState<'key' | 'environment' | 'none'>(provider.credentialEnv ? 'environment' : isNew || provider.credentialRef ? 'key' : 'none');
  const [apiKey, setApiKey] = useState('');
  const [reveal, setReveal] = useState(false);
  const [advanced, setAdvanced] = useState(providerType(provider) === 'openai-compatible' || Boolean(provider.credentialEnv)
    || provider.baseUrl.replace(/\/$/, '') !== PROVIDER_CATALOG[providerType(provider)].baseUrl.replace(/\/$/, ''));
  const [available, setAvailable] = useState<string[]>([]);
  const [manualModel, setManualModel] = useState('');
  const [testModel, setTestModel] = useState(provider.models[0] ?? '');
  const [busy, setBusy] = useState<'list' | 'test' | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<{ operation: 'list' | 'test'; value: ProviderConnectionResult } | null>(null);
  const version = useRef(0);
  const mounted = useRef(true);
  const savingRef = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; version.current++; void window.devflowDesktop?.cancelProviderConnection().catch(() => {}); };
  }, []);
  useEffect(() => {
    version.current++;
    setBusy(null); setResult(null); setAvailable([]);
    void window.devflowDesktop?.cancelProviderConnection().catch(() => {});
  }, [draft.protocol, draft.baseUrl, draft.credentialEnv, draft.credentialRef, apiKey, source]);
  useEffect(() => {
    version.current++; setResult(null); setBusy(null);
    void window.devflowDesktop?.cancelProviderConnection().catch(() => {});
  }, [testModel]);

  const request = (operation: 'list' | 'test'): ProviderConnectionRequest => ({
    protocol: draft.protocol, baseUrl: draft.baseUrl.trim(), operation,
    credentialEnv: source === 'environment' ? draft.credentialEnv.trim() : '',
    ...(source === 'key' && apiKey.trim() ? { apiKey: apiKey.trim() }
      : source === 'key' && draft.credentialRef ? { credentialRef: draft.credentialRef } : {}),
    ...(operation === 'test' ? { model: testModel } : {}),
  });
  const connect = async (operation: 'list' | 'test') => {
    const bridge = window.devflowDesktop;
    if (!bridge) { setError('请在 DevFlow 桌面版中配置和测试 API Key。'); return; }
    if (source === 'key' && !apiKey.trim() && !draft.credentialRef) { setError('请填写 API Key。'); return; }
    const generation = ++version.current;
    setBusy(operation); setError(''); setResult(null);
    try {
      const binding = await bridge.prepareProviderConnection(request(operation));
      if (generation !== version.current) return;
      const value = binding.ok ? await bridge.testProviderConnection(binding.bindingId) : binding;
      if (generation !== version.current) return;
      setResult({ operation, value });
      if (value.ok && operation === 'list') setAvailable(value.models);
    } catch { if (generation === version.current) setResult({ operation, value: { ok: false, code: 'network' } }); }
    finally { if (generation === version.current) setBusy(null); }
  };
  const addModel = (value: string) => {
    const model = value.trim();
    if (!model || model.length > 120 || /[\u0000-\u001f\u007f]/.test(model)) { setError('模型名称需为 1 至 120 个字符。'); return; }
    if (!draft.models.includes(model)) {
      if (draft.models.length >= 100) { setError('最多添加 100 个模型，单个名称不超过 120 个字符。'); return; }
      setDraft({ ...draft, models: [...draft.models, model] });
    }
    setTestModel(model); setManualModel(''); setError('');
  };
  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (savingRef.current) return;
    let createdRef: string | undefined;
    savingRef.current = true; setSaving(true); setError('');
    try {
      if (!draft.name.trim()) throw new Error('请输入供应商名称。');
      const url = new URL(draft.baseUrl.trim());
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error('请输入有效的 HTTP 或 HTTPS 服务地址。');
      const baseUrl = url.href.replace(/\/$/, '');
      const credentialEnv = source === 'environment' ? draft.credentialEnv.trim() : '';
      if (source === 'environment' && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(credentialEnv)) throw new Error('请输入有效的环境变量名称。');
      if (!draft.models.length) throw new Error('请至少选择或添加一个模型。');
      let credentialRef = source === 'key' ? draft.credentialRef : undefined;
      if (source === 'key') {
        if (!window.devflowDesktop) throw new Error('请在 DevFlow 桌面版中配置和测试 API Key。');
        if (apiKey.trim()) {
          const stored = await window.devflowDesktop.saveProviderCredential({ protocol: draft.protocol, baseUrl, apiKey: apiKey.trim() });
          if (!stored.ok) throw new Error(CONNECTION_ERRORS[stored.code]);
          credentialRef = createdRef = stored.credentialRef;
        } else if (!credentialRef) throw new Error('请填写 API Key。');
      }
      if (!mounted.current) return;
      onSave({ ...draft, providerType: providerType(draft), name: draft.name.trim(), baseUrl, credentialEnv, credentialRef });
      createdRef = undefined;
      if (provider.credentialRef && provider.credentialRef !== credentialRef) {
        retireProviderCredential(provider.credentialRef);
      }
    } catch (caught) { if (mounted.current) setError(caught instanceof TypeError ? '请输入有效的 HTTP 或 HTTPS 服务地址。' : caught instanceof Error ? caught.message : '操作失败，请重试。'); }
    finally {
      if (createdRef) void window.devflowDesktop?.removeProviderCredential(createdRef).catch(() => {});
      savingRef.current = false;
      if (mounted.current) setSaving(false);
    }
  };
  const close = () => { if (!savingRef.current) onClose(); };
  const changeType = (type: keyof typeof PROVIDER_CATALOG) => {
    setDraft({ ...draft, ...PROVIDER_CATALOG[type], providerType: type, credentialRef: undefined, credentialEnv: '', models: [] });
    setApiKey(''); setSource('key'); setTestModel(''); setManualModel(''); setError(''); setAdvanced(type === 'openai-compatible');
  };
  const failed = result && !result.value.ok;
  return <Modal title={t(isNew ? '添加供应商' : '编辑供应商')} onClose={close} className="settings-editor-modal provider-editor">
    <form onSubmit={(event) => { void save(event); }} onInvalidCapture={() => setAdvanced(true)}>
      <div className="provider-fields"><fieldset disabled={saving}>
        <label htmlFor="provider-type">{t('供应商')}</label><select id="provider-type" value={providerType(draft)} onChange={(event) => changeType(event.target.value as keyof typeof PROVIDER_CATALOG)}>
          {Object.entries(PROVIDER_CATALOG).map(([id, entry]) => <option key={id} value={id}>{t(entry.name)}</option>)}
        </select>
        {source === 'key' && <><label htmlFor="provider-key">API Key{draft.credentialRef && <span className="provider-key-status">{t('已加密保存')}</span>}</label><div className="provider-key-input"><input id="provider-key" type={reveal ? 'text' : 'password'} autoComplete="off" spellCheck={false} maxLength={4096} value={apiKey} placeholder={t(draft.credentialRef ? '留空保留现有 API Key' : '输入 API Key')} onChange={(event) => setApiKey(event.target.value)} /><button type="button" className="wb-icon" aria-label={t(reveal ? '隐藏 API Key' : '显示 API Key')} title={t(reveal ? '隐藏 API Key' : '显示 API Key')} onClick={() => setReveal(!reveal)}>{reveal ? <EyeOff size={16} /> : <Eye size={16} />}</button></div></>}
        {source === 'environment' && <><label htmlFor="provider-credential">{t('凭据环境变量')}</label><input id="provider-credential" maxLength={128} pattern="[A-Za-z_][A-Za-z0-9_]*" value={draft.credentialEnv} spellCheck={false} onChange={(event) => setDraft({ ...draft, credentialEnv: event.target.value })} /></>}
        <div className="provider-model-heading"><label htmlFor="provider-model-options">{t('模型')}</label><button type="button" className="wb-button" disabled={Boolean(busy)} onClick={() => { void connect('list'); }}>{busy === 'list' ? <LoaderCircle size={14} className="settings-test-spinner" /> : <RefreshCw size={14} />}{t('获取模型')}</button></div>
        <select id="provider-model-options" value="" disabled={!available.length} onChange={(event) => addModel(event.target.value)}><option value="">{t(available.length ? '选择要添加的模型' : '尚未获取模型')}</option>{available.filter((model) => !draft.models.includes(model)).map((model) => <option key={model} value={model}>{model}</option>)}</select>
        <div className="provider-manual-model"><input aria-label={t('手动添加模型')} placeholder={t('输入模型 ID')} value={manualModel} maxLength={120} spellCheck={false} onChange={(event) => setManualModel(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter') { event.preventDefault(); addModel(manualModel); } }} /><button type="button" className="wb-icon" disabled={!manualModel.trim()} title={t('添加模型')} aria-label={t('添加模型')} onClick={() => addModel(manualModel)}><Plus size={17} /></button></div>
        {draft.models.length > 0 && <ul className="provider-selected-models" aria-label={t('已选模型')}>{draft.models.map((model) => <li key={model}><span>{model}</span><button type="button" className="wb-icon" aria-label={t('移除 {{name}}', { name: model })} title={t('移除 {{name}}', { name: model })} onClick={() => { const models = draft.models.filter((item) => item !== model); setDraft({ ...draft, models }); if (testModel === model) setTestModel(models[0] ?? ''); }}><X size={13} /></button></li>)}</ul>}
        <label htmlFor="provider-test-model">{t('测试模型')}</label><select id="provider-test-model" value={testModel} disabled={Boolean(busy) || !draft.models.length} onChange={(event) => setTestModel(event.target.value)}><option value="">{t('选择模型')}</option>{draft.models.map((model) => <option key={model} value={model}>{model}</option>)}</select>
        <p className="provider-test-note">{t('测试会向所选模型发送简短请求，可能产生少量费用。')}</p>
        <details className="provider-advanced" open={advanced} onToggle={(event) => setAdvanced(event.currentTarget.open)}><summary>{t('高级设置')}</summary>
          <label htmlFor="provider-name">{t('供应商名称')}</label><input id="provider-name" required maxLength={120} value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} />
          <label htmlFor="provider-url">{t('API 地址')}</label><input id="provider-url" type="url" required maxLength={2048} value={draft.baseUrl} spellCheck={false} placeholder="https://api.example.com/v1" onChange={(event) => setDraft({ ...draft, baseUrl: event.target.value, credentialRef: undefined })} />
          <label htmlFor="provider-source">{t('身份验证')}</label><select id="provider-source" value={source} onChange={(event) => { setSource(event.target.value as typeof source); setApiKey(''); }}><option value="key">API Key</option><option value="environment">{t('环境变量')}</option><option value="none">{t('无需鉴权')}</option></select>
        </details>
        <label className="settings-inline-checkbox"><input type="checkbox" checked={draft.enabled} onChange={(event) => setDraft({ ...draft, enabled: event.target.checked })} />{t('启用供应商')}</label>
      </fieldset></div>
      {error && <p className="wb-error" role="alert">{t(error)}</p>}
      {result && <p className={`settings-feedback ${failed ? 'is-error' : ''}`} role={failed ? 'alert' : 'status'}>{result.value.ok
        ? <><Check size={14} />{result.operation === 'list' ? t('已获取 {{count}} 个模型', { count: result.value.modelCount }) : t('连接成功 · {{latency}} ms', { latency: result.value.latencyMs })}</>
        : t(CONNECTION_ERRORS[result.value.code], { name: draft.credentialEnv, status: result.value.status })}</p>}
      <footer><button type="button" className="wb-button settings-test-connection" disabled={Boolean(busy) || saving || !testModel} onClick={() => { void connect('test'); }}>{busy === 'test' ? <LoaderCircle size={15} className="settings-test-spinner" /> : <PlugZap size={15} />}{t(busy === 'test' ? '正在测试…' : '测试连接')}</button><button type="button" className="wb-button" disabled={saving} onClick={close}>{t('取消')}</button><button type="submit" className="wb-button primary" disabled={saving || Boolean(busy)}>{t(saving ? '正在保存…' : '保存')}</button></footer>
    </form>
  </Modal>;
}
