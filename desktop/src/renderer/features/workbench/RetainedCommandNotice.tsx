import { useTranslation } from 'react-i18next';
import type { RunCommand } from '../../../shared/runControl';
import './RetainedCommandNotice.css';

export function RetainedCommandNotice({ request }: { request: RunCommand<unknown> }) {
  const { t } = useTranslation();
  return <aside className="retained-command" aria-label={t('原请求待确认')}>
    <p>{t('先前请求结果待确认，本次请求未发送。')}</p>
    <details open><summary>{t('原请求内容')}</summary>
      <code>{request.idempotencyKey}</code><pre tabIndex={0}>{JSON.stringify(request.body, null, 2)}</pre>
    </details>
  </aside>;
}
