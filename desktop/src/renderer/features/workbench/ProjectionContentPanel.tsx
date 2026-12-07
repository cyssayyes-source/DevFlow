import { useEffect, useMemo, useSyncExternalStore } from 'react';
import { ChevronLeft, ChevronRight, RotateCcw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { ProjectionContentBridge, ProjectionContentReference } from '../../../shared/projectionContent';
import { ProjectionContentModel } from './projectionContentModel';
import './ProjectionContentPanel.css';

const unavailable: ProjectionContentBridge = { readProjection: async () => ({ ok: false, code: 'PROJECTION_UNAVAILABLE' }) };

export function ProjectionContentPanel({ runId, reference, bridge }: {
  runId: string; reference: ProjectionContentReference; bridge?: ProjectionContentBridge;
}) {
  const { t } = useTranslation();
  const source = bridge ?? window.devflowDesktop ?? unavailable;
  const { artifact_id, sha256, size_bytes, classification, total_code_points, projection_rule_version } = reference;
  const model = useMemo(() => new ProjectionContentModel(source, runId, { artifact_id, sha256, size_bytes, classification, total_code_points, projection_rule_version }),
    [source, runId, artifact_id, sha256, size_bytes, classification, total_code_points, projection_rule_version]);
  const state = useSyncExternalStore(model.subscribe, model.snapshot, model.snapshot);
  useEffect(() => { void model.load(); return () => model.cancel(); }, [model]);
  const page = state.page;
  const busy = state.phase === 'loading';
  return <section className="projection-content" aria-label={t('投影正文')} aria-busy={busy}>
    <div className="projection-toolbar">
      <span role="status">{page ? t('字符 {{start}}–{{end}} / {{total}}', { start: page.total_code_points ? page.offset + 1 : 0,
        end: page.offset + [...page.text].length, total: page.total_code_points })
        : t(busy ? '正在读取正文' : state.phase === 'failed' ? '正文读取失败' : '正文尚未加载')}</span>
      <button className="wb-icon" type="button" title={t('上一页')} aria-label={t('上一页')}
        disabled={!page || page.offset === 0 || busy} onClick={() => void model.load(Math.max(0, page!.offset - model.limit))}><ChevronLeft size={16} /></button>
      <button className="wb-icon" type="button" title={t('下一页')} aria-label={t('下一页')}
        disabled={!page || page.next_offset === null || busy} onClick={() => void model.load(page!.next_offset!)}><ChevronRight size={16} /></button>
      <button className="wb-icon" type="button" title={t('重新读取')} aria-label={t('重新读取')}
        disabled={busy} onClick={() => void model.load(state.offset)}><RotateCcw size={15} /></button>
    </div>
    <pre className="projection-text" tabIndex={0}>{page?.text ?? ''}</pre>
  </section>;
}
