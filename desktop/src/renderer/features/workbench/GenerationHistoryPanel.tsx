import { useEffect, useState, useSyncExternalStore } from 'react';
import { ArrowUpRight, ChevronLeft, ChevronRight, RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { GenerationAttemptView } from '../../../shared/nativeGeneration';
import { GenerationHistoryModel } from './generationHistoryModel';
import './GenerationHistoryPanel.css';

export interface HistoryRunSelection { readonly runId: string; readonly sessionId: string; readonly workspaceId: string }
function label(entry: GenerationAttemptView): string {
  if (entry.outcome === 'unknown') return '发送结果待核实';
  if (entry.outcome === 'not_sent' || entry.outcome === 'cancelled') return '未发送';
  const status = entry.status;
  if (status?.authorization === 'revoked' || status?.state === 'revoked') return '已撤销';
  if (status?.operation_pending) return '正在处理发送';
  if (status?.execution === 'failed') return '任务启动失败';
  if (status?.run) return '任务已创建';
  return status?.expired ? '发送请求已过期' : '尚未创建任务';
}

export function GenerationHistoryPanel({ model, workspaceId, sessionId, selectedRunId, currentRunId, onOpenRun, onCurrentRun }: {
  model: GenerationHistoryModel; workspaceId: string; sessionId: string; selectedRunId?: string; currentRunId?: string;
  onOpenRun?: (selection: HistoryRunSelection) => void; onCurrentRun: () => void;
}) {
  const { t, i18n } = useTranslation();
  const state = useSyncExternalStore(model.subscribe, model.snapshot);
  const [page, setPage] = useState(0);
  useEffect(() => { setPage(0); }, [workspaceId, sessionId]);
  const entries = state.entries.filter((entry) => entry.workspaceId === workspaceId && entry.sessionId === sessionId).reverse();
  const lastPage = Math.max(0, Math.ceil(entries.length / 5) - 1), actualPage = Math.min(page, lastPage);
  const items = entries.slice(actualPage * 5, actualPage * 5 + 5);
  if (!entries.length && !state.error) return null;
  const busy = state.loading || state.resolving !== null;
  const pending = entries.filter((entry) => entry.outcome === 'unknown' || entry.status?.operation_pending).length;
  return <details className="generation-history" aria-label={t('发送记录')}>
    <summary><span>{t('发送记录')}</span><span className="generation-history-count">{pending ? t('{{count}} 条待核实', { count: pending }) : entries.length}</span></summary>
    <div className="generation-history-toolbar">
      <span role="status">{t(!state.available ? '发送记录暂不可查询' : state.loading ? '正在读取记录' : '发送记录')}</span>
      {selectedRunId !== currentRunId && currentRunId && <button className="wb-icon small" type="button" aria-label={t('返回当前任务')} title={t('返回当前任务')} onClick={onCurrentRun}><ArrowUpRight size={15} /></button>}
      <button className="wb-icon small" type="button" disabled={!state.available || busy} aria-label={t('刷新发送记录')} title={t('刷新发送记录')} onClick={() => void model.load()}><RefreshCw size={15} /></button>
    </div>
    {state.error && <p className="generation-history-error" role="alert">{t(state.error === 'GENERATION_HISTORY_MISMATCH' ? '发送记录不一致，已保留原记录' : '发送记录查询失败，已保留原记录')}</p>}
    <ol className="generation-history-list">
      {items.map((entry) => {
        const run = entry.status?.run;
        const createdAt = typeof run?.created_at === 'string' ? run.created_at : null;
        return <li key={entry.handle} data-attempt-handle={entry.handle}>
          <div className="generation-history-fact"><span role="status">{t(label(entry))}</span>
            <small>{run ? `${run.provider_id} / ${run.model_id}` : entry.requestId}</small>
            {createdAt && <time dateTime={createdAt}>{new Intl.DateTimeFormat(i18n.language, { dateStyle: 'short', timeStyle: 'short' }).format(new Date(createdAt))}</time>}
          </div>
          <div className="generation-history-actions">
            <button className="wb-icon small" type="button" disabled={!state.available || busy || !entry.status}
              aria-label={t('查询原发送结果')} title={t(entry.status ? '查询原发送结果' : '准备回执不可用')}
              onClick={() => void model.resolve(entry.handle)}><RefreshCw size={15} /></button>
            {run && onOpenRun && <button className="wb-icon small" type="button" aria-label={t('查看已创建任务')} title={t('查看已创建任务')}
              disabled={run.id === selectedRunId} onClick={() => onOpenRun({ runId: run.id, workspaceId: entry.workspaceId, sessionId: entry.sessionId })}><ArrowUpRight size={15} /></button>}
          </div>
        </li>;
      })}
    </ol>
    {lastPage > 0 && <nav className="generation-history-pages" aria-label={t('发送记录分页')}>
      <button className="wb-icon small" type="button" disabled={actualPage === 0} aria-label={t('上一页')} title={t('上一页')} onClick={() => setPage(actualPage - 1)}><ChevronLeft size={15} /></button>
      <span>{t('第 {{page}} 页', { page: actualPage + 1 })}</span>
      <button className="wb-icon small" type="button" disabled={actualPage === lastPage} aria-label={t('下一页')} title={t('下一页')} onClick={() => setPage(actualPage + 1)}><ChevronRight size={15} /></button>
    </nav>}
  </details>;
}
