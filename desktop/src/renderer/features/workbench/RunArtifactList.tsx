import { useState } from 'react';
import { FileText, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { ArtifactView } from '../../../shared/runProjection';
import type { ProjectionContentBridge } from '../../../shared/projectionContent';
import { ProjectionContentPanel } from './ProjectionContentPanel';

export function RunArtifactList({ runId, items, contentBridge }: {
  runId: string; items: readonly ArtifactView[]; contentBridge?: ProjectionContentBridge;
}) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<string | null>(null);
  return <>{items.map((item) => <article className="run-fact-item" key={item.id}>
    <header><strong>{item.display_name ?? item.kind}</strong><button type="button" className="wb-icon"
      aria-label={t(selected === item.id ? '关闭正文' : '查看正文')} title={t(selected === item.id ? '关闭正文' : '查看正文')}
      aria-expanded={selected === item.id} onClick={() => setSelected(selected === item.id ? null : item.id)}>
      {selected === item.id ? <X size={16} /> : <FileText size={16} />}</button></header>
    <p className="run-fact-muted">{item.kind} · {t('字节数：{{count}}', { count: item.size })}</p>
    <details><summary>{t('产物来源')}</summary><dl className="run-fact-details">
      <dt>{t('产物')}</dt><dd><code>{item.id}</code></dd>
      <dt>{t('正文摘要')}</dt><dd><code>{item.content_hash}</code></dd>
      <dt>{t('来源原件')}</dt><dd><code>{item.source_artifact_id}</code></dd>
      <dt>{t('投影规则版本')}</dt><dd>{item.projection_rule_version}</dd>
      <dt>{t('创建时间')}</dt><dd><time dateTime={item.created_at}>{item.created_at}</time></dd>
    </dl></details>
    {selected === item.id && <ProjectionContentPanel runId={runId} bridge={contentBridge} reference={{
      artifact_id: item.id, sha256: item.content_hash, size_bytes: item.size,
      classification: item.classification, projection_rule_version: item.projection_rule_version }} />}
  </article>)}</>;
}
