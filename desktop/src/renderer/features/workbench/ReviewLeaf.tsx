import { useTranslation } from 'react-i18next';
import type { ReviewValue } from '../../../shared/humanInteraction';

export function ReviewLeaf({ value }: { value: ReviewValue }) {
  const { t } = useTranslation();
  if (value.type === 'redacted') return <span className="hitl-redacted">{t('已脱敏')} ({t({ credential: '凭据', project_secret: '项目秘密', sensitive_content: '敏感内容' }[value.reason])})</span>;
  if (value.type === 'null') return <code>null</code>;
  if (value.type === 'boolean') return <code>{value.value ? 'true' : 'false'}</code>;
  return <span className="hitl-value">{String(value.value)}</span>;
}
