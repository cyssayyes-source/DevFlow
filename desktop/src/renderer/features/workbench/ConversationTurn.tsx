import { useEffect, useState } from 'react';
import { PanelRightOpen } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { MessageView, RunStoreState } from '../../../shared/runProjection';
import type { LocalSendView } from './generationSendModel';
import { ConversationMessage, type SourceSelection } from './RunFactsPanel';
import { selectableMessage } from './sourceSelection';
import { ConversationBody } from './ConversationBody';

export function processLabel(state: RunStoreState | null): string {
  if (!state || state.stale || ['blocked', 'closed', 'reconnecting'].includes(state.connection)) return '状态未同步';
  const run = state.snapshot?.run;
  if (!run) return '正在读取任务记录';
  const labels: Record<string, string> = { queued: '正在等待调度', succeeded: '处理完成', failed: '处理失败',
    cancelled: '已取消', cancelling: '正在取消', waiting_approval: '等待审批', waiting_input: '等待回答',
    recovering: '恢复结果待核实', recovery_required: '需要恢复处理' };
  if (labels[run.status]) return labels[run.status];
  if (run.pause_status === 'paused') return '已暂停';
  if (run.pause_status === 'requested') return '正在等待暂停';
  if (state.snapshot?.tools.some((tool) => tool.status === 'started')) return '正在执行工具';
  return '正在处理，等待阶段更新';
}

export function PendingConversationTurn({ send }: { send: LocalSendView }) {
  const { t } = useTranslation();
  const [now, setNow] = useState(Date.now());
  const active = send.phase === 'preparing' || send.phase === 'dispatching';
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active]);
  const labels = { preparing: '正在准备配置', dispatching: '正在创建任务', unknown: '发送结果待核实',
    not_sent: '本轮未发送', created: '正在读取任务记录' };
  return <section className="conversation-turn" aria-label={t('本轮对话')} data-testid="pending-conversation-turn">
    <article className="run-fact-message run-chat-message is-user"><header><strong>{t('用户')}</strong></header><ConversationBody text={send.text} /></article>
    <p className="conversation-process" role="status">{t(labels[send.phase])}{active && <span> · {Math.max(0, Math.floor((now - send.startedAt) / 1000))} {t('秒')}</span>}</p>
    {send.phase === 'unknown' && <p className="run-fact-muted">{t('原发送结果待确认，不会自动重新发送。')}</p>}
  </section>;
}

export function ConversationTurn({ state, messages, fallbackText, sourceSelection, onInspect }: {
  state: RunStoreState | null; messages: readonly MessageView[]; fallbackText?: string;
  sourceSelection?: SourceSelection; onInspect: () => void;
}) {
  const { t } = useTranslation();
  const snapshot = state?.snapshot, run = snapshot?.run;
  const [now, setNow] = useState(Date.now());
  const terminal = Boolean(run && ['succeeded', 'failed', 'cancelled'].includes(run.status));
  const ticking = Boolean(run && !terminal && !state?.stale && run.pause_status === 'active'
    && !['recovering', 'recovery_required'].includes(run.status));
  useEffect(() => {
    if (!ticking) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [ticking]);
  const createdAt = typeof run?.created_at === 'string' ? Date.parse(run.created_at) : NaN;
  const finishedAt = typeof run?.finished_at === 'string' ? Date.parse(run.finished_at) : NaN;
  const seconds = Math.floor(((terminal ? finishedAt : now) - createdAt) / 1000);
  const elapsed = seconds < 60 ? t('累计 {{seconds}} 秒', { seconds })
    : seconds < 3600 ? t('累计 {{minutes}} 分 {{seconds}} 秒', { minutes: Math.floor(seconds / 60), seconds: seconds % 60 })
      : t('累计 {{hours}} 小时 {{minutes}} 分', { hours: Math.floor(seconds / 3600), minutes: Math.floor(seconds % 3600 / 60) });
  const combined = new Map(messages.map((item) => [item.id, item]));
  for (const message of snapshot?.messages.items ?? []) combined.set(message.id, message);
  const all = [...combined.values()];
  const users = all.filter((message) => message.role === 'user' && message.usage_class !== 'superseded');
  const result = all.find((message) => message.id === run?.result_message_id && message.usage_class === 'run_result' && message.role === 'assistant');
  const source = (message: MessageView) => sourceSelection && (sourceSelection.ids.includes(message.id) || selectableMessage(message, state))
    ? { checked: sourceSelection.ids.includes(message.id), disabled: sourceSelection.disabled, toggle: () => sourceSelection.toggle(message) } : undefined;
  return <section className="conversation-turn" aria-label={t('本轮对话')} data-run-id={run?.id}>
    {users.map((message) => <ConversationMessage key={message.id} message={message} source={source(message)} diagnostics={false} />)}
    {!users.length && fallbackText && <article className="run-fact-message run-chat-message is-user"><header><strong>{t('用户')}</strong></header><ConversationBody text={fallbackText} /></article>}
    <details className="conversation-process">
      <summary>{t(processLabel(state))}{Number.isFinite(seconds) && seconds >= 0 && <span> · {elapsed}</span>}</summary>
      {snapshot ? <ol className="conversation-steps">
        <li>{t('任务已创建')}</li>
        {snapshot.tools.map((tool) => <li key={tool.call_id}><span>{tool.tool_name}</span><span>{t(({ planned: '已计划', started: '已启动', succeeded: '已完成', failed: '失败', denied: '已拒绝', cancelled: '已取消', unknown: '状态未知' })[tool.status])}</span>
          <details><summary>{t('步骤详情')}</summary>{tool.summary && <p>{tool.summary}</p>}<code>{tool.call_id}</code></details></li>)}
        {run?.status === 'succeeded' && <li>{t('处理完成')}</li>}
      </ol> : <p>{t('等待任务快照')}</p>}
      <button type="button" className="wb-button" onClick={onInspect}><PanelRightOpen size={15} />{t('任务详情')}</button>
    </details>
    {result && <ConversationMessage message={result} source={source(result)} diagnostics={false} />}
    {run?.status === 'failed' && <p className="conversation-outcome" role="status">{t('本轮失败')}{run.error_summary ? `：${run.error_summary}` : ''}</p>}
    {run?.status === 'cancelled' && <p className="conversation-outcome" role="status">{t('本轮已取消')}</p>}
    {run?.status === 'succeeded' && !result && <p className="run-fact-muted">{t('任务已结束，正式答复正在同步')}</p>}
  </section>;
}
