import { useEffect, useId, useMemo, useSyncExternalStore } from 'react';
import { RetainedCommandNotice } from './RetainedCommandNotice';
import { ChevronFirst, ChevronRight, Plus, RotateCcw, Send, Trash2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { RunStoreState } from '../../../shared/runProjection';
import type { RunPageBridge } from '../../../shared/runPages';
import { RunActionsModel, runActionBlock, type RecoveryDraft, type RecoveryJudgment } from './runActionsModel';
import { emptyPageState, RunPageModel } from './runPageModel';
import './RunRecoveryPanel.css';

const judgments = { not_started: '未启动', completed: '已完成', stopped: '已停止', unknown: '仍不确定' } as const;
const errors: Readonly<Record<string, string>> = {
  RECOVERY_EXPLANATION_REQUIRED: '请填写核实说明', RECOVERY_TOO_LARGE: '核实内容超过大小限制，草稿已保留',
  RECOVERY_CALL_REQUIRED: '请选择待核实调用', RECOVERY_CALL_CHANGED: '调用记录已变化，请重新选择',
  RECOVERY_JUDGMENT_REQUIRED: '请选择人工判断', RECOVERY_EVIDENCE_INVALID: '证据引用须为不重复的有效 ID',
  COMMAND_HISTORY_FULL: '待处理请求已达上限',
};
const emptySubscribe = () => () => {};
const emptySnapshot = () => emptyPageState;

export function RunRecoveryPanel({ state, model, controlAvailable, pageBridge }: {
  state: RunStoreState | null; model: RunActionsModel; controlAvailable: boolean; pageBridge?: RunPageBridge;
}) {
  const { t } = useTranslation();
  const id = useId();
  useSyncExternalStore(model.subscribe, model.revision, model.revision);
  useEffect(() => model.reconcile(state), [model, state]);
  const run = state?.snapshot?.run;
  const bridge = pageBridge ?? window.devflowDesktop;
  const pages = useMemo(() => bridge && run && !state?.stale ? new RunPageModel(bridge,
    { runId: run.id, version: run.version, sequence: run.last_event_seq, collection: 'tools' }) : null,
  [bridge, run?.id, run?.version, run?.last_event_seq, state?.stale]);
  const pageState = useSyncExternalStore(pages?.subscribe ?? emptySubscribe, pages?.snapshot ?? emptySnapshot, emptySnapshot);
  useEffect(() => () => pages?.cancel(), [pages]);
  if (!run || !state?.snapshot) return null;
  const entry = model.view(run.id, 'recheck');
  if (!['recovering', 'recovery_required'].includes(run.status) && !entry.sending && !entry.result) return null;
  const draft = model.recoveryDraft(run.id);
  const locked = entry.sending || ['unknown', 'accepted'].includes(entry.result?.outcome ?? '');
  const page = pageState.value?.collection === 'tools' ? pageState.value : undefined;
  const calls = (page?.items ?? state.snapshot.tools).filter((call) => ['started', 'unknown'].includes(call.status));
  const hasMore = page ? page.hasMore : state.snapshot.next_tools_cursor !== null;
  const selected = draft.selected;
  const changed = selected && (selected.version !== run.version || selected.sequence !== run.last_event_seq);
  const update = (patch: Partial<Pick<RecoveryDraft, 'action' | 'judgment' | 'evidenceRefs' | 'explanation'>>) => model.editRecovery(run.id, patch);
  const outcome = entry.result?.outcome;
  return <section className="run-recovery" aria-label={t('恢复处理')}>
    <header><h2>{t('恢复处理')}</h2><span>{t('版本 {{version}}', { version: run.version })}</span></header>
    {run.recovery_reason && <p>{run.recovery_reason}</p>}
    {!controlAvailable && <p role="status">{t('控制操作暂不可用')}</p>}
    {state.stale && <p role="status">{t('连接未同步，显示上次确认的记录')}</p>}
    <form onSubmit={(event) => { event.preventDefault(); void model.submitRecovery(state, controlAvailable); }}>
      <label htmlFor={`${id}-action`}>{t('处理意图')}</label>
      <select id={`${id}-action`} disabled={locked} value={draft.action}
        onChange={(event) => update({ action: event.target.value as RecoveryDraft['action'] })}>
        <option value="resolve_call">{t('调用核实')}</option><option value="finish_failed">{t('请求安全失败终结')}</option>
      </select>
      {draft.action === 'resolve_call' && <>
        <label htmlFor={`${id}-call`}>{t('待核实调用')}</label>
        <select id={`${id}-call`} disabled={locked || state.stale || pageState.loading} value={changed ? '' : selected?.call.call_id ?? ''}
          onChange={(event) => model.selectRecoveryCall(state, event.target.value, page)}>
          <option value="">{t('选择调用')}</option>
          {selected && !calls.some((call) => call.call_id === selected.call.call_id) && <option value={selected.call.call_id}>
            {selected.call.tool_name} / {selected.call.call_id}</option>}
          {calls.map((call) => <option key={call.call_id} value={call.call_id}>{call.tool_name} / {call.call_id}</option>)}
        </select>
        {!calls.length && <p>{t('当前页无待核实调用')}</p>}
        {selected && <div className="run-recovery-call"><code>{selected.call.call_id}</code>
          <span>{t(selected.call.status === 'started' ? '已启动' : '未知')}</span>
          {selected.call.summary && <p>{selected.call.summary}</p>}</div>}
        {changed && <p role="status">{t('调用记录已变化，请重新选择')}</p>}
        <nav className="run-recovery-pages" aria-label={t('工具调用')}>
          <button type="button" title={t('返回第一页')} aria-label={t('返回第一页')}
            disabled={locked || !pages || pageState.loading || (!page?.page && !pageState.error)} onClick={() => void pages?.load('first')}><ChevronFirst size={17} /></button>
          <span>{t('第 {{page}} 页', { page: (page?.page ?? 0) + 1 })}</span>
          <button type="button" title={t('下一页')} aria-label={t('下一页')} disabled={locked || !pages || pageState.loading || !hasMore}
            onClick={() => void pages?.load('next')}><ChevronRight size={17} /></button>
          {hasMore && <span>{t('当前快照之外还有记录')}</span>}
          {pageState.loading && <span role="status">{t('正在读取记录')}</span>}
          {pageState.error && <span role="status">{t(pageState.error === 'RUN_PAGE_CHANGED' ? '记录已变化，等待最新快照' : '记录读取失败')}</span>}
        </nav>
        <label htmlFor={`${id}-judgment`}>{t('人工判断')}</label>
        <select id={`${id}-judgment`} disabled={locked} value={draft.judgment}
          onChange={(event) => update({ judgment: event.target.value as RecoveryJudgment | '' })}>
          <option value="">{t('选择判断')}</option>
          {Object.entries(judgments).map(([value, label]) => <option key={value} value={value}>{t(label)}</option>)}
        </select>
        <fieldset disabled={locked}><legend>{t('证据引用')}</legend>
          {draft.evidenceRefs.map((reference, index) => <div className="run-recovery-reference" key={index}>
            <label className="run-recovery-reference-label" htmlFor={`${id}-ref-${index}`}>{t('证据引用 {{index}}', { index: index + 1 })}</label>
            <input id={`${id}-ref-${index}`} value={reference} autoComplete="off" spellCheck={false}
              onChange={(event) => update({ evidenceRefs: draft.evidenceRefs.map((value, item) => item === index ? event.target.value : value) })} />
            <button type="button" title={t('删除引用')} aria-label={t('删除引用')} disabled={draft.evidenceRefs.length === 1}
              onClick={() => update({ evidenceRefs: draft.evidenceRefs.filter((_, item) => item !== index) })}><Trash2 size={16} /></button>
          </div>)}
          <button type="button" title={t('添加引用')} aria-label={t('添加引用')} disabled={draft.evidenceRefs.length >= 32}
            onClick={() => update({ evidenceRefs: [...draft.evidenceRefs, ''] })}><Plus size={17} /></button>
        </fieldset>
      </>}
      <label htmlFor={`${id}-explanation`}>{t('核实说明')}</label>
      <textarea id={`${id}-explanation`} rows={4} disabled={locked} value={draft.explanation}
        onChange={(event) => update({ explanation: event.target.value })} />
      {entry.error && <p role="alert">{t(errors[entry.error] ?? '操作尚未发送')}</p>}
      <footer><button className="wb-button" type="submit" disabled={locked || Boolean(runActionBlock(state, 'recheck', controlAvailable)) || entry.error === 'COMMAND_HISTORY_FULL'}>
        <Send size={16} />{t(draft.action === 'resolve_call' ? '提交核实' : '请求终结')}</button></footer>
      {entry.sending && <p role="status">{t('正在提交')}</p>}
      {entry.restored && outcome === 'unknown' && entry.attempt && <RetainedCommandNotice request={entry.attempt.request} />}
      {outcome && <div className="run-recovery-result" role="status"><span>{t(outcome === 'accepted' ? '已接收，等待任务状态更新'
        : outcome === 'unknown' ? '提交结果待确认，草稿已保留' : outcome === 'rejected' ? '请求被拒绝，草稿已保留' : '尚未发送，草稿已保留')}</span>
        {outcome === 'unknown' && <button className="wb-button" type="button" disabled={!controlAvailable || entry.sending}
          onClick={() => void model.retryUnknown(state, 'recheck', controlAvailable)}><RotateCcw size={16} />{t('重试原请求')}</button>}</div>}
    </form>
  </section>;
}
