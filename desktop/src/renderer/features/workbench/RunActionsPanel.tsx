import { useEffect, useId, useSyncExternalStore } from 'react';
import { Pause, Play, RotateCcw, SearchCheck, Send, Square } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { RunStoreState } from '../../../shared/runProjection';
import { RunActionsModel, runActionBlock, type RunAction } from './runActionsModel';
import { RetainedCommandNotice } from './RetainedCommandNotice';
import './RunActionsPanel.css';

const commands = [
  { action: 'pause', label: '暂停', icon: Pause }, { action: 'continue', label: '继续', icon: Play },
  { action: 'recheck', label: '重新核实', icon: SearchCheck }, { action: 'retry', label: '新建重试任务', icon: RotateCcw },
  { action: 'cancel', label: '取消任务', icon: Square },
] as const;

export function RunActionsPanel({ state, model, controlAvailable, recoveryAvailable = false, showGuidance = true }: {
  state: RunStoreState | null; model: RunActionsModel; controlAvailable: boolean; recoveryAvailable?: boolean; showGuidance?: boolean;
}) {
  const { t } = useTranslation();
  const draftId = useId();
  useSyncExternalStore(model.subscribe, model.revision, model.revision);
  useEffect(() => model.reconcile(state), [model, state]);
  const run = state?.snapshot?.run;
  if (!run) return null;
  const guidance = model.view(run.id, 'guidance');
  const available = (action: RunAction) => controlAvailable && (action !== 'recheck' || recoveryAvailable);
  const locked = (action: RunAction) => {
    const entry = model.view(run.id, action);
    return Boolean(runActionBlock(state, action, available(action)) || entry.sending
      || ['accepted', 'unknown'].includes(entry.result?.outcome ?? '') || entry.error === 'COMMAND_HISTORY_FULL');
  };
  const result = (action: RunAction) => {
    const entry = model.view(run.id, action);
    if (entry.sending) return <span role="status">{t('正在提交')}</span>;
    if (!entry.result) return null;
    const message = entry.result.outcome === 'accepted' ? '已接收，等待任务状态更新'
      : action === 'guidance' ? entry.result.outcome === 'unknown' ? '提交结果待确认，草稿已保留'
        : entry.result.outcome === 'rejected' ? '请求被拒绝，草稿已保留' : '尚未发送，草稿已保留'
        : entry.result.outcome === 'unknown' ? '操作结果待确认' : entry.result.outcome === 'rejected' ? '操作请求被拒绝' : '操作尚未发送';
    return <div className="run-action-result" role="status"><span>{t(message)}</span>
      {entry.restored && entry.result.outcome === 'unknown' && entry.attempt && <RetainedCommandNotice request={entry.attempt.request} />}
      {entry.result.outcome === 'unknown' && <button className="wb-button" type="button" disabled={!available(action)}
        onClick={() => void model.retryUnknown(state, action, available(action))}><RotateCcw size={15} />{t('重试原请求')}</button>}</div>;
  };
  const newRunId = model.newRunId(run.id);
  const visibleCommands = commands.filter(({ action }) => {
    const entry = model.view(run.id, action);
    const block = runActionBlock(state, action, true);
    return entry.result || entry.sending || (action !== 'retry' && !['COMMAND_STATE_CHANGED', 'GENERATION_CONFIRMATION_REQUIRED'].includes(block ?? ''));
  });
  const hasGuidance = showGuidance && (runActionBlock(state, 'guidance', true) !== 'COMMAND_STATE_CHANGED' || Boolean(guidance.result) || guidance.sending);
  if (!visibleCommands.length && !hasGuidance && !newRunId) return null;
  return <section className={`run-actions${showGuidance ? '' : ' run-actions-compact'}`} aria-label={t('任务操作')}>
    {showGuidance && <header><h2>{t('任务操作')}</h2>{run.pause_status !== 'active' && <span>{t(run.pause_status === 'paused' ? '已暂停' : '暂停请求中')}</span>}</header>}
    {!controlAvailable && <p className="run-action-warning" role="status">{t('控制操作暂不可用')}</p>}
    {state?.stale && <p className="run-action-warning" role="status">{t('连接未同步，显示上次确认的记录')}</p>}
    <div className="run-action-commands">{visibleCommands.map(({ action, label, icon: Icon }) => {
      return <div key={action} className="run-action-command"><button type="button" className="wb-button" disabled={locked(action)}
        onClick={() => void model.submit(state, action, available(action))}><Icon size={16} />{t(label)}</button>{result(action)}</div>;
    })}</div>
    {newRunId && <p>{t('新任务')} <code>{newRunId}</code></p>}
    {hasGuidance && <form onSubmit={(event) => { event.preventDefault(); void model.submit(state, 'guidance', controlAvailable); }}>
      <label htmlFor={draftId}>{t('运行中引导')}</label>
      <textarea id={draftId} rows={3} value={guidance.draft} disabled={guidance.sending || ['unknown', 'accepted'].includes(guidance.result?.outcome ?? '')}
        aria-invalid={Boolean(guidance.error)} aria-describedby={guidance.error ? `${draftId}-error` : undefined}
        onChange={(event) => model.editGuidance(run.id, event.target.value)} />
      {guidance.error && <p id={`${draftId}-error`} role="alert">{t(guidance.error === 'GUIDANCE_EMPTY' ? '请输入引导内容'
        : guidance.error === 'GUIDANCE_TOO_LARGE' ? '引导超过大小限制，草稿已保留' : '待处理请求已达上限')}</p>}
      <footer><span>{t('已应用 / 已接收输入')}: {run.applied_input_seq} / {run.received_input_seq}</span>
        <button type="submit" className="wb-button" disabled={locked('guidance')}><Send size={16} />{t('提交引导')}</button></footer>
      {result('guidance')}
    </form>}
  </section>;
}
