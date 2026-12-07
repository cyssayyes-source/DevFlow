import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowUp, Check, ChevronDown, FileText, LockKeyhole, Plus, ShieldCheck, ShieldOff, X } from 'lucide-react';
import { FloatingPanel } from './FloatingPanel';
import { ModelSelector } from './ModelSelector';
import type { FileArtifact, PermissionPreset, WorkbenchSettings } from './types';
import './ComposerMenus.css';

const PERMISSIONS = [
  { value: 'deny', label: '默认拒绝', Icon: LockKeyhole },
  { value: 'ask', label: '请求审批', Icon: ShieldCheck },
  { value: 'allow', label: '完全放开', Icon: ShieldOff },
] as const;

export function Composer({ draft, onChange, onAttach, attachments, onRemove, settings, onSettings, onSettingsChange, onManageProviders, error }: {
  draft: string; onChange: (value: string) => void; onSubmit: () => void; onAttach: () => void;
  attachments: FileArtifact[]; onRemove: (id: string) => void; settings: WorkbenchSettings; onSettings: () => void; error: string;
  onSettingsChange: (patch: Partial<WorkbenchSettings>) => void; onManageProviders: () => void;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const permissionAnchor = useRef<HTMLButtonElement>(null);
  const [menu, setMenu] = useState<'permission' | null>(null);
  const { t } = useTranslation();
  const permission = PERMISSIONS.find(({ value }) => value === settings.permission) ?? PERMISSIONS[1];
  const PermissionIcon = permission.Icon;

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

  return <div className="wb-composer-area">
    {error && <div className="wb-send-error" role="alert">{error}<button onClick={onSettings}>{t('连接设置')}</button></div>}
    <form className="wb-composer" onSubmit={(event) => { event.preventDefault(); }}>
      {attachments.length > 0 && <div className="wb-attachments">{attachments.map((file) => <span key={file.id}><FileText size={14} /><span>{file.path}</span><button type="button" title={t('移除 {{name}}', { name: file.path })} aria-label={t('移除 {{name}}', { name: file.path })} onClick={() => onRemove(file.id)}><X size={13} /></button></span>)}</div>}
      <textarea ref={ref} aria-label={t('任务说明')} placeholder={t('向 DevFlow 描述你的任务…')} value={draft} maxLength={20000} onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) event.preventDefault(); }} />
      <div className="wb-composer-toolbar"><div className="wb-composer-options">
        <button type="button" className="wb-icon" title={t('添加文件')} aria-label={t('添加文件')} onClick={onAttach}><Plus size={19} /></button>
        <button ref={permissionAnchor} type="button" className="wb-permission" title={t(permission.label)} aria-label={t('权限预设')} aria-haspopup="dialog" aria-expanded={menu === 'permission'}
          onClick={() => setMenu(menu === 'permission' ? null : 'permission')}
          onKeyDown={(event) => { if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); setMenu('permission'); } }}>
          <PermissionIcon size={14} aria-hidden="true" /><span className="wb-permission-label">{t(permission.label)}</span><ChevronDown size={12} aria-hidden="true" />
        </button>
      </div><div className="wb-composer-options"><ModelSelector settings={settings} onChange={onSettingsChange} onManageProviders={onManageProviders} />
        <button className="wb-send" type="submit" aria-label={t('发送任务')} title={t('新任务发送尚未接入，草稿会自动保存')} disabled><ArrowUp size={19} /></button>
      </div></div>
    </form>
    <div className="wb-composer-meta"><span>{t('新任务发送尚未接入，草稿会自动保存')}</span></div>
    {menu === 'permission' && <FloatingPanel anchor={permissionAnchor} onClose={() => setMenu(null)} label={t('权限预设')} width={240} className="wb-composer-menu">
      <div className="wb-floating-heading">{t('权限预设')}</div>
      <div role="menu" aria-label={t('权限预设')}>
        {PERMISSIONS.map(({ value, label, Icon }) => <button key={value} type="button" className="wb-floating-option" role="menuitemradio" aria-checked={settings.permission === value} onClick={() => choosePermission(value)}>
          <Icon size={16} aria-hidden="true" /><span>{t(label)}</span>{settings.permission === value && <Check size={15} aria-hidden="true" />}
        </button>)}
      </div>
    </FloatingPanel>}
  </div>;
}
