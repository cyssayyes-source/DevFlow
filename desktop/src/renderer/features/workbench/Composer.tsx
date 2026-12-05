import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowUp, Check, ChevronDown, FileText, LockKeyhole, Plus, Search, Settings2, ShieldCheck, ShieldOff, X } from 'lucide-react';
import { FloatingPanel } from './FloatingPanel';
import type { FileArtifact, PermissionPreset, WorkbenchSettings } from './types';
import './ComposerMenus.css';

const PERMISSIONS = [
  { value: 'deny', label: '默认拒绝', Icon: LockKeyhole },
  { value: 'ask', label: '请求审批', Icon: ShieldCheck },
  { value: 'allow', label: '完全放开', Icon: ShieldOff },
] as const;

export function Composer({ draft, onChange, onSubmit, onAttach, attachments, onRemove, settings, onSettings, onSettingsChange, onManageProviders, error }: {
  draft: string; onChange: (value: string) => void; onSubmit: () => void; onAttach: () => void;
  attachments: FileArtifact[]; onRemove: (id: string) => void; settings: WorkbenchSettings; onSettings: () => void; error: string;
  onSettingsChange: (patch: Partial<WorkbenchSettings>) => void; onManageProviders: () => void;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const permissionAnchor = useRef<HTMLButtonElement>(null);
  const modelAnchor = useRef<HTMLButtonElement>(null);
  const [menu, setMenu] = useState<'permission' | 'model' | null>(null);
  const [query, setQuery] = useState('');
  const { t } = useTranslation();
  const permission = PERMISSIONS.find(({ value }) => value === settings.permission) ?? PERMISSIONS[1];
  const PermissionIcon = permission.Icon;
  const modelGroups = useMemo(() => {
    const groups = settings.providers.filter((provider) => provider.enabled).map((provider) => ({
      id: provider.id,
      name: provider.name,
      models: [...new Set(provider.models)].filter((model) => model.trim()),
    }));
    if (!settings.selectedProviderId && settings.modelName.trim()) {
      groups.push({ id: '', name: t('未关联供应商'), models: [settings.modelName] });
    }
    return groups.filter((group) => group.models.length);
  }, [settings.providers, settings.selectedProviderId, settings.modelName, t]);
  const search = query.trim().toLocaleLowerCase();
  const visibleGroups = modelGroups.map((group) => ({
    ...group,
    models: group.name.toLocaleLowerCase().includes(search) ? group.models
      : group.models.filter((model) => model.toLocaleLowerCase().includes(search)),
  })).filter((group) => group.models.length);

  useEffect(() => {
    if (!ref.current) return;
    ref.current.style.height = 'auto';
    ref.current.style.height = `${Math.min(180, Math.max(56, ref.current.scrollHeight))}px`;
  }, [draft]);

  const choosePermission = (value: PermissionPreset) => {
    onSettingsChange({ permission: value });
    setMenu(null);
    permissionAnchor.current?.focus();
  };
  const chooseModel = (providerId: string, modelName: string) => {
    onSettingsChange({ selectedProviderId: providerId, modelName });
    setMenu(null);
    modelAnchor.current?.focus();
  };
  const openModels = () => {
    setQuery('');
    setMenu('model');
  };

  return <div className="wb-composer-area">
    {error && <div className="wb-send-error" role="alert">{error}<button onClick={onSettings}>{t('连接设置')}</button></div>}
    <form className="wb-composer" onSubmit={(event) => { event.preventDefault(); onSubmit(); }}>
      {attachments.length > 0 && <div className="wb-attachments">{attachments.map((file) => <span key={file.id}><FileText size={14} /><span>{file.path}</span><button type="button" title={t('移除 {{name}}', { name: file.path })} aria-label={t('移除 {{name}}', { name: file.path })} onClick={() => onRemove(file.id)}><X size={13} /></button></span>)}</div>}
      <textarea ref={ref} aria-label={t('任务说明')} placeholder={t('向 DevFlow 描述你的任务…')} value={draft} maxLength={20000} onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); if (draft.trim()) onSubmit(); } }} />
      <div className="wb-composer-toolbar"><div className="wb-composer-options">
        <button type="button" className="wb-icon" title={t('添加文件')} aria-label={t('添加文件')} onClick={onAttach}><Plus size={19} /></button>
        <button ref={permissionAnchor} type="button" className="wb-permission" title={t(permission.label)} aria-label={t('权限预设')} aria-haspopup="dialog" aria-expanded={menu === 'permission'}
          onClick={() => setMenu(menu === 'permission' ? null : 'permission')}
          onKeyDown={(event) => { if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); setMenu('permission'); } }}>
          <PermissionIcon size={14} aria-hidden="true" /><span className="wb-permission-label">{t(permission.label)}</span><ChevronDown size={12} aria-hidden="true" />
        </button>
      </div><div className="wb-composer-options"><button ref={modelAnchor} type="button" className="wb-model" aria-label={t('选择模型')} title={settings.modelName || t('选择模型')} aria-haspopup="dialog" aria-expanded={menu === 'model'}
        onClick={() => menu === 'model' ? setMenu(null) : openModels()}
        onKeyDown={(event) => { if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); openModels(); } }}><span>{settings.modelName || t('选择模型')}</span><ChevronDown size={13} aria-hidden="true" /></button>
        <button className="wb-send" type="submit" aria-label={t('发送任务')} title={t('发送任务')} disabled={!draft.trim()}><ArrowUp size={19} /></button>
      </div></div>
    </form>
    <div className="wb-composer-meta"><span><span className="wb-status-dot" />{t('任务服务未连接')}</span><span>{t('受控本机')}</span></div>
    {menu === 'permission' && <FloatingPanel anchor={permissionAnchor} onClose={() => setMenu(null)} label={t('权限预设')} width={240} className="wb-composer-menu">
      <div className="wb-floating-heading">{t('权限预设')}</div>
      <div role="menu" aria-label={t('权限预设')}>
        {PERMISSIONS.map(({ value, label, Icon }) => <button key={value} type="button" className="wb-floating-option" role="menuitemradio" aria-checked={settings.permission === value} onClick={() => choosePermission(value)}>
          <Icon size={16} aria-hidden="true" /><span>{t(label)}</span>{settings.permission === value && <Check size={15} aria-hidden="true" />}
        </button>)}
      </div>
    </FloatingPanel>}
    {menu === 'model' && <FloatingPanel anchor={modelAnchor} onClose={() => setMenu(null)} label={t('选择模型')} width={320} align="end" className="wb-composer-menu wb-model-menu">
      <div className="wb-floating-search"><Search size={15} aria-hidden="true" /><input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder={t('搜索模型')} aria-label={t('搜索模型')} spellCheck={false} /></div>
      <div className="wb-model-results" role="listbox" aria-label={t('可用模型')}>
        {visibleGroups.map((group) => <div key={group.id} role="group" aria-label={group.name}>
          <div className="wb-floating-heading">{group.name}</div>
          {group.models.map((model) => {
            const selected = settings.selectedProviderId === group.id && settings.modelName === model;
            return <button key={model} type="button" className="wb-floating-option" role="option" aria-selected={selected} onClick={() => chooseModel(group.id, model)}>
              <span>{model}</span>{selected && <Check size={15} aria-hidden="true" />}
            </button>;
          })}
        </div>)}
      </div>
      {!visibleGroups.length && <div className="wb-floating-empty" role="status">{t(modelGroups.length ? '未找到匹配模型' : '暂无可用模型')}</div>}
      <button type="button" className="wb-floating-footer" onClick={() => { setMenu(null); onManageProviders(); }}><Settings2 size={15} aria-hidden="true" />{t(modelGroups.length ? '管理供应商' : '配置供应商')}</button>
    </FloatingPanel>}
  </div>;
}
