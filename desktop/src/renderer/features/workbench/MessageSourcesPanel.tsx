import { useEffect, useRef, useState } from 'react';
import { Quote, Trash2, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { FloatingPanel } from './FloatingPanel';
import type { SelectedMessageSource } from './sourceSelection';
import './MessageSourcesPanel.css';

export function MessageSourcesPanel({ messages, sessionId, disabled, onRemove }: {
  messages: readonly SelectedMessageSource[]; sessionId: string; disabled: boolean; onRemove: (id: string | null) => void;
}) {
  const { t } = useTranslation();
  const anchor = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => { setOpen(false); }, [sessionId]);
  return <>
    <button ref={anchor} type="button" className="wb-icon message-sources-trigger" aria-label={t('上下文消息')}
      title={t('已选 {{count}} 条上下文消息', { count: messages.length })} aria-haspopup="dialog" aria-expanded={open}
      onClick={() => setOpen(!open)}><Quote size={16} /><span>{messages.length}</span></button>
    {open && <FloatingPanel anchor={anchor} onClose={() => setOpen(false)} label={t('上下文消息')}
      align="end" width={360} className="message-sources-panel">
      <div className="wb-floating-heading">{t('已选 {{count}} 条上下文消息', { count: messages.length })}</div>
      {messages.length ? <ul>{messages.map((message) => <li key={message.id}>
        <div><strong>{t(message.role === 'user' ? '用户请求' : '正式结果')}</strong>
          <p>{message.preview || t('正文以引用保存')}</p></div>
        <button type="button" className="wb-icon small" disabled={disabled} title={t('移除上下文消息')}
          aria-label={t('移除上下文消息')} onClick={() => onRemove(message.id)}><X size={14} /></button>
      </li>)}</ul> : <p className="message-sources-empty">{t('未选择上下文消息')}</p>}
      {messages.length > 0 && <button type="button" className="wb-button" disabled={disabled} onClick={() => onRemove(null)}>
        <Trash2 size={14} />{t('清空选择')}</button>}
    </FloatingPanel>}
  </>;
}
