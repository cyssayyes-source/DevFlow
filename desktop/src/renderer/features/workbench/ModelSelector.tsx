import { useRef, useState } from 'react';
import { Check, ChevronDown, Search, Settings2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { FloatingPanel } from './FloatingPanel';
import type { WorkbenchSettings } from './types';
import './ComposerMenus.css';

export function ModelSelector({ settings, onChange, onManageProviders }: {
  settings: WorkbenchSettings; onChange: (patch: Partial<WorkbenchSettings>) => void; onManageProviders: () => void;
}) {
  const { t } = useTranslation();
  const anchor = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [providerFilter, setProviderFilter] = useState('');
  const providers = settings.providers.filter((provider) => provider.enabled);
  const selectedProvider = providers.find((provider) => provider.id === settings.selectedProviderId);
  const label = settings.modelName ? `${selectedProvider?.name ?? t('未关联供应商')} / ${settings.modelName}` : t('选择模型');
  const groups = providers.filter((provider) => !providerFilter || provider.id === providerFilter).map((provider) => ({
    ...provider,
    models: provider.models.filter((model) => `${provider.name} ${model}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())),
  })).filter((provider) => provider.models.length);
  const show = () => { setQuery(''); setProviderFilter(''); setOpen(true); };
  return <>
    <button ref={anchor} type="button" className="wb-model" aria-label={t('选择模型')} title={label} aria-haspopup="dialog" aria-expanded={open}
      onClick={() => open ? setOpen(false) : show()}
      onKeyDown={(event) => { if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); show(); } }}>
      <span>{label}</span><ChevronDown size={13} aria-hidden="true" />
    </button>
    {open && <FloatingPanel anchor={anchor} onClose={() => setOpen(false)} label={t('选择模型')} width={340} align="end" className="wb-composer-menu wb-model-menu">
      <div className="wb-floating-search"><Search size={15} aria-hidden="true" /><input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder={t('搜索供应商或模型')} aria-label={t('搜索模型')} spellCheck={false} /></div>
      <div className="wb-model-provider-filter"><select aria-label={t('筛选供应商')} value={providerFilter} onChange={(event) => setProviderFilter(event.target.value)}><option value="">{t('全部供应商')}</option>{providers.map((provider) => <option key={provider.id} value={provider.id}>{provider.name}</option>)}</select></div>
      <div className="wb-model-results" role="listbox" aria-label={t('可用模型')}>
        {groups.map((provider) => <div key={provider.id} role="group" aria-label={provider.name}><div className="wb-floating-heading">{provider.name}</div>
          {provider.models.map((model) => {
            const selected = settings.selectedProviderId === provider.id && settings.modelName === model;
            return <button key={model} type="button" className="wb-floating-option" role="option" aria-selected={selected} onClick={() => {
              onChange({ selectedProviderId: provider.id, modelName: model }); setOpen(false); anchor.current?.focus();
            }}><span>{model}</span>{selected && <Check size={15} aria-hidden="true" />}</button>;
          })}
        </div>)}
      </div>
      {!groups.length && <div className="wb-floating-empty" role="status">{t(providers.some((provider) => provider.models.length) ? '未找到匹配模型' : '暂无可用模型')}</div>}
      <button type="button" className="wb-floating-footer" onClick={() => { setOpen(false); onManageProviders(); }}><Settings2 size={15} />{t(providers.length ? '管理供应商' : '配置供应商')}</button>
    </FloatingPanel>}
  </>;
}
