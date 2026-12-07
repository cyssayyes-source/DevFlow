import { useEffect, useId, useRef, useState } from 'react';
import { Repeat2, Save, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { FloatingPanel } from './FloatingPanel';
import './RunLimitPanel.css';

/** A local next-task preference; it never mutates the selected Run or a model profile. */
export function RunLimitPanel({ value, onChange, sessionId }: {
  value: number | null; onChange: (value: number | null) => void; sessionId: string;
}) {
  const { t } = useTranslation();
  const anchor = useRef<HTMLButtonElement>(null);
  const id = useId();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState('');
  const number = draft === '' ? null : Number(draft);
  const valid = number === null || (/^\d+$/.test(draft) && Number.isSafeInteger(number) && number >= 1);
  const changed = valid && number !== value;
  useEffect(() => { setOpen(false); }, [sessionId]);
  useEffect(() => { if (open) setDraft(value === null ? '' : String(value)); }, [open, value]);
  const close = () => { setOpen(false); anchor.current?.focus(); };
  const save = () => { if (changed) { onChange(number); close(); } };
  return <>
    <button ref={anchor} type="button" className="wb-icon run-limit-trigger" aria-label={t('推理轮次上限')}
      title={value === null ? t('推理轮次上限：未设置') : t('推理轮次上限：{{count}}', { count: value })}
      aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(!open)}><Repeat2 size={16} /></button>
    {open && <FloatingPanel anchor={anchor} onClose={() => setOpen(false)} label={t('推理轮次上限')}
      align="end" width={300} className="run-limit-panel">
      <div className="wb-floating-heading">{t('推理轮次上限')}</div>
      <div className="run-limit-field">
        <label htmlFor={id}>{t('最大轮次')}</label>
        <input id={id} type="number" inputMode="numeric" min={1} max={Number.MAX_SAFE_INTEGER} step={1}
          placeholder={t('未设置')} value={draft} aria-invalid={!valid} aria-describedby={!valid ? `${id}-error` : undefined}
          onChange={(event) => setDraft(event.target.value)} onKeyDown={(event) => {
            if (event.key === 'Enter') { event.preventDefault(); event.stopPropagation(); save(); }
          }} />
        {!valid && <p id={`${id}-error`} role="alert">{t('请输入 1 至 {{max}} 的整数', { max: Number.MAX_SAFE_INTEGER })}</p>}
      </div>
      <div className="run-limit-actions">
        <button type="button" className="wb-button" onClick={close}><X size={14} />{t('取消')}</button>
        <button type="button" className="wb-button" disabled={!changed} onClick={save}><Save size={14} />{t('保存')}</button>
      </div>
    </FloatingPanel>}
  </>;
}
