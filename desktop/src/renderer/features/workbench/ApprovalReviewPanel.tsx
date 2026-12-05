import { useEffect, useMemo, useState } from 'react';
import { ChevronLeft, ChevronRight, RotateCcw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { ApprovalView } from '../../../shared/humanInteraction';
import type { ApprovalDisplay } from '../../../shared/approvalDisplay';
import type { ApprovalReviewBridge, ApprovalReviewResult } from '../../../shared/approvalReview';
import { ReviewLeaf } from './ReviewLeaf';
import { approvalDisplayRows } from './approvalDisplayRows';

const unavailable: ApprovalReviewBridge = { readApprovalReview: async () => ({ ok: false, code: 'APPROVAL_REVIEW_UNAVAILABLE' }) };
const PAGE_SIZE = 100;

/** Displays the verified tree as data; no display value becomes executable arguments. */
export function ApprovalReviewPanel({ approval, active, bridge, onVerified }: {
  approval: ApprovalView; active: boolean; bridge?: ApprovalReviewBridge; onVerified: (verified: boolean) => void;
}) {
  const { t } = useTranslation();
  const source = bridge ?? window.devflowDesktop ?? unavailable;
  const identity = JSON.stringify(approval);
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ identity: string; result: ApprovalReviewResult } | null>(null);
  const [page, setPage] = useState(0);
  useEffect(() => {
    let current = true;
    onVerified(false);
    setResult(null);
    setPage(0);
    if (active) {
      const selected = JSON.parse(identity) as ApprovalView;
      const request = { runId: selected.run_id, approvalId: selected.id, revision: selected.approval_revision,
        version: selected.version, bindingHash: selected.binding_hash };
      void source.readApprovalReview(request).then((value) => {
        if (!current) return;
        const matched = value.ok && Object.keys(value.request).length === 5
          && Object.entries(request).every(([key, expected]) => value.request[key as keyof typeof request] === expected);
        setResult({ identity, result: value.ok && !matched ? { ok: false, code: 'APPROVAL_REVIEW_CHANGED' } : value });
      }).catch(() => { if (current) setResult({ identity, result: { ok: false, code: 'APPROVAL_REVIEW_FAILED' } }); });
    }
    return () => { current = false; onVerified(false); };
  }, [source, identity, active, attempt, onVerified]);
  const current = active && result?.identity === identity ? result.result : null;
  const document: ApprovalDisplay | null = current?.ok ? current.document : null;
  const rows = useMemo(() => document ? approvalDisplayRows(document) : [], [document]);
  useEffect(() => { onVerified(Boolean(document)); return () => onVerified(false); }, [document, onVerified]);
  const start = page * PAGE_SIZE;
  return <section className="approval-review" aria-label={t('完整审批参数')} aria-busy={active && !current}>
    <div className="projection-toolbar"><span role="status">{document
      ? t('参数项 {{start}}–{{end}} / {{total}}', { start: start + 1, end: Math.min(start + PAGE_SIZE, rows.length), total: rows.length })
      : t(!active ? '此审批已不可审阅' : current ? '完整参数校验失败，暂不可批准' : '正在校验完整审批参数')}</span>
      <button className="wb-icon" type="button" title={t('上一页')} aria-label={t('上一页')}
        disabled={!document || page === 0} onClick={() => setPage(page - 1)}><ChevronLeft size={16} /></button>
      <button className="wb-icon" type="button" title={t('下一页')} aria-label={t('下一页')}
        disabled={!document || start + PAGE_SIZE >= rows.length} onClick={() => setPage(page + 1)}><ChevronRight size={16} /></button>
      <button className="wb-icon" type="button" title={t('重新读取')} aria-label={t('重新读取')}
        disabled={!active || !current} onClick={() => setAttempt(attempt + 1)}><RotateCcw size={15} /></button>
    </div>
    {document && <dl className="hitl-review approval-review-tree">{rows.slice(start, start + PAGE_SIZE).map((row) => <div key={row.path}>
      <dt><code>{JSON.stringify(row.path)}</code></dt><dd>{row.kind === 'container'
        ? <code>{row.type === 'object' ? '{}' : '[]'} ({row.size})</code> : <ReviewLeaf value={row.value} />}</dd>
    </div>)}</dl>}
  </section>;
}
