import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Folder, Settings2, UserRound } from 'lucide-react';
import { FloatingPanel } from './FloatingPanel';
import type { WorkbenchSettings, Workspace } from './types';
import './AccountMenu.css';

export interface AccountMenuProps {
  settings: WorkbenchSettings;
  workspace: Workspace | undefined;
  workspaceCount: number;
  onManageProviders: () => void;
  onProfile: () => void;
}

export function AccountMenu({ settings, workspace, workspaceCount, onManageProviders, onProfile }: AccountMenuProps) {
  const { t } = useTranslation();
  const anchor = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const displayName = settings.displayName.trim() || t('本地用户');
  const initial = settings.displayName.trim() ? Array.from(settings.displayName.trim())[0]!.toLocaleUpperCase(settings.locale) : '';

  return <>
    <button ref={anchor} className="wb-account-trigger" type="button" title={t('账户信息')} aria-label={t('账户信息')} aria-haspopup="dialog" aria-expanded={open}
      onClick={() => setOpen(!open)} onKeyDown={(event) => { if (event.key === 'ArrowRight' || event.key === 'ArrowDown') { event.preventDefault(); setOpen(true); } }}>
      {initial ? <span aria-hidden="true">{initial}</span> : <UserRound size={16} aria-hidden="true" />}
    </button>
    {open && <FloatingPanel anchor={anchor} onClose={() => setOpen(false)} label={t('账户信息')} side="right" align="end" width={320} className="wb-account-menu">
      <header className="wb-account-identity">
        <span className="wb-account-avatar" aria-hidden="true">{initial || <UserRound size={20} />}</span>
        <div><strong>{displayName}</strong><span>{t('本地账户')}</span></div>
      </header>
      <section className="wb-account-workspace" aria-label={t('当前工作区')}>
        <div className="wb-account-label">{t('当前工作区')}</div>
        <div className="wb-account-workspace-name"><Folder size={14} aria-hidden="true" /><strong>{workspace?.name ?? t('未选择工作区')}</strong></div>
        {workspace && <p title={workspace.path}>{workspace.path}</p>}
        <div className="wb-account-workspace-count"><span>{t('工作区数量')}</span><span>{workspaceCount}</span></div>
      </section>
      <section className="wb-account-providers" aria-label={t('供应商余额')}>
        <div className="wb-account-provider-heading"><span>{t('供应商')}</span><span>{t('余额')}</span></div>
        {settings.providers.length ? <ul>
          {settings.providers.map((provider) => <li key={provider.id}>
            <div><strong>{provider.name}</strong><span>{t(provider.enabled ? '已启用' : '已停用')}</span></div>
            <span className="wb-account-balance" aria-label={t('余额暂不可用')} title={t('余额暂不可用')}>--</span>
          </li>)}
        </ul> : <p className="wb-account-empty">{t('尚未配置供应商')}</p>}
      </section>
      <button type="button" className="wb-floating-footer" onClick={() => { setOpen(false); onManageProviders(); }}><Settings2 size={15} aria-hidden="true" />{t('管理供应商')}</button>
      <button type="button" className="wb-floating-footer" onClick={() => { setOpen(false); onProfile(); }}><UserRound size={15} aria-hidden="true" />{t('基本信息')}</button>
    </FloatingPanel>}
  </>;
}
