import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Activity, Bug, Files, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { RunStoreState } from '../../../shared/runProjection';
import { RunFactsPanel, type RunFactCollection } from './RunFactsPanel';

const groups = [
  { id: 'execution', label: '执行', icon: Activity, sections: [['tools', '工具步骤'], ['messages', '过程记录'], ['inputs', '输入历史']] },
  { id: 'changes', label: '变更', icon: Files, sections: [['changes', '文件变更'], ['validation', '验证记录'], ['currentValidation', '当前适用性'], ['artifacts', '产物']] },
  { id: 'diagnostics', label: '诊断', icon: Bug, sections: [['overview', '运行诊断']] },
] as const;

export function ExecutionInspector({ state, artifactsAvailable, validationAvailable, onClose, children, snapshotOnly = false }: {
  state: RunStoreState | null; artifactsAvailable: boolean; validationAvailable: boolean; onClose: () => void; children?: ReactNode; snapshotOnly?: boolean;
}) {
  const { t } = useTranslation();
  const [group, setGroup] = useState(0);
  const [collection, setCollection] = useState<RunFactCollection>('tools');
  const close = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    const original = document.activeElement;
    close.current?.focus();
    return () => { if (original instanceof HTMLElement && original.isConnected) original.focus(); };
  }, []);
  const sections = groups[group].sections.filter(([id]) => (id !== 'artifacts' || artifactsAvailable) && (id !== 'currentValidation' || validationAvailable));
  const activeCollection = sections.some(([id]) => id === collection) ? collection : sections[0][0];
  return <aside ref={panel} className="execution-inspector" aria-label={t('任务详情')} onKeyDown={(event) => {
    if (event.key === 'Escape') { event.stopPropagation(); onClose(); }
    if (event.key === 'Tab' && window.innerWidth < 1340) {
      const elements = [...(panel.current?.querySelectorAll<HTMLElement>('button:not(:disabled), select:not(:disabled), summary, [tabindex="0"]') ?? [])]
        .filter((element) => element.getClientRects().length > 0);
      const target = event.shiftKey && document.activeElement === elements[0] ? elements.at(-1)
        : !event.shiftKey && document.activeElement === elements.at(-1) ? elements[0] : undefined;
      if (target) { event.preventDefault(); target.focus(); }
    }
  }}>
    <header><h2>{t('任务详情')}</h2><button ref={close} type="button" className="wb-icon" title={t('关闭详情')} aria-label={t('关闭详情')} onClick={onClose}><X size={18} /></button></header>
    <div className="execution-inspector-tabs" role="tablist" aria-label={t('详情分类')}>
      {groups.map(({ id, label, icon: Icon, sections: items }, index) => <button key={id} type="button" role="tab" aria-selected={index === group}
        tabIndex={index === group ? 0 : -1} onClick={() => { setGroup(index); setCollection(items[0][0]); }} onKeyDown={(event) => {
          const next = event.key === 'ArrowRight' ? (index + 1) % groups.length : event.key === 'ArrowLeft' ? (index + groups.length - 1) % groups.length : null;
          if (next === null) return;
          event.preventDefault(); setGroup(next); setCollection(groups[next].sections[0][0]);
          (event.currentTarget.parentElement?.children[next] as HTMLElement)?.focus();
        }}><Icon size={15} />{t(label)}</button>)}
    </div>
    <div className="execution-inspector-body">
      {sections.length > 1 && <label className="execution-section-picker">{t('记录类型')}<select aria-label={t('记录类型')} value={activeCollection} onChange={(event) => setCollection(event.target.value as RunFactCollection)}>
        {sections.map(([id, label]) => <option key={id} value={id}>{t(label)}</option>)}
      </select></label>}
      {group === 0 && <p className="run-fact-muted">{t('执行图暂不可用')}</p>}
      <RunFactsPanel state={state} collection={activeCollection} artifactsAvailable={artifactsAvailable} validationAvailable={validationAvailable} snapshotOnly={snapshotOnly} />
      {group === 2 && children}
    </div>
  </aside>;
}
