import { useId, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Activity, FileCheck2, GitCompareArrows, MessagesSquare, Terminal } from 'lucide-react';
import type { MessageView, RunStoreState } from '../../../shared/runProjection';
import './RunFactsPanel.css';

const labels: Readonly<Record<string, string>> = {
  queued: '排队中', running: '运行中', waiting_input: '等待回答', waiting_approval: '等待审批',
  recovering: '恢复中', recovery_required: '需要恢复处理', cancelling: '正在取消', cancelled: '已取消',
  succeeded: '已成功', failed: '失败', active: '未暂停', requested: '暂停请求中', paused: '已暂停',
  passed: '验证通过', not_run: '未执行验证', inconclusive: '验证无定论', planned: '已计划', started: '已启动',
  denied: '已拒绝', unknown: '未知', applying: '应用中', applied: '已应用', partial: '部分完成',
  measured: '已测量', estimated: '估算', process: '过程记录', run_result: '正式结果', superseded: '已被替代',
  draft: '草稿', final: '已定稿', controlled_local: '受控本机', isolated: '隔离执行',
};
const tabs = [
  { id: 'overview', label: '概览', icon: Activity }, { id: 'messages', label: '消息', icon: MessagesSquare },
  { id: 'tools', label: '工具调用', icon: Terminal }, { id: 'changes', label: '变更记录', icon: GitCompareArrows },
  { id: 'validation', label: '验证记录', icon: FileCheck2 },
] as const;
type Tab = typeof tabs[number]['id'];

function Message({ message }: { message: MessageView }) {
  const { t } = useTranslation();
  return <article className="run-fact-message" aria-label={t(labels[message.usage_class])}>
    <header><strong>{t(message.role === 'user' ? '用户' : labels[message.usage_class])}</strong><span>{t(labels[message.status])}</span></header>
    {message.content !== undefined ? <pre tabIndex={0}>{message.content}</pre> : <p className="run-fact-muted">{t('正文以引用保存，当前页面未载入')}</p>}
    {message.partial_reason && <p>{message.partial_reason}</p>}
    {message.superseded_reason && <p>{message.superseded_reason}</p>}
    <details><summary>{t('消息来源')}</summary><dl className="run-fact-details">
      <dt>{t('消息')}</dt><dd><code>{message.id}</code></dd>
      <dt>{t('上下文版本')}</dt><dd>{message.context_revision ?? t('无')}</dd>
      <dt>{t('依据输入序号')}</dt><dd>{message.based_input_seq ?? t('无')}</dd>
      <dt>{t('模型步骤')}</dt><dd><code>{message.source_model_step_id ?? t('无')}</code></dd>
      <dt>{t('模型请求')}</dt><dd><code>{message.source_attempt_id ?? t('无')}</code></dd>
      <dt>{t('输入记录')}</dt><dd><code>{message.source_input_entry_id ?? t('无')}</code></dd>
      {message.content_ref && <><dt>{t('正文引用')}</dt><dd><code>{message.content_ref}</code></dd></>}
    </dl></details>
  </article>;
}

/** Read-only display of main-validated facts. A summary never proves execution or validation. */
export function RunFactsPanel({ state }: { state: RunStoreState | null }) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [tab, setTab] = useState<Tab>('overview');
  if (!state?.snapshot) return <div className="run-facts" role="status">{t(state?.connection === 'blocked' ? '任务记录暂不可用' : '等待任务快照')}</div>;
  const { snapshot } = state;
  const { run, budget } = snapshot;
  const format = (value: number) => new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 2 }).format(value);
  const label = (value: string) => t(labels[value] ?? value);
  const result = snapshot.messages.items.find((message) => message.id === run.result_message_id && message.usage_class === 'run_result');
  const more = (cursor: string | null) => cursor !== null ? <p className="run-fact-muted">{t('当前快照之外还有记录')}</p> : null;
  const keyboard = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const next = event.key === 'ArrowRight' ? (index + 1) % tabs.length : event.key === 'ArrowLeft' ? (index + tabs.length - 1) % tabs.length
      : event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : null;
    if (next === null) return;
    event.preventDefault();
    setTab(tabs[next].id);
    document.getElementById(`${id}-${tabs[next].id}`)?.focus();
  };
  return <section className="run-facts" aria-label={t('任务记录')}>
    <header className="run-facts-header"><h2>{t('任务记录')}</h2><div><span>{label(run.status)}</span><span>{label(run.pause_status)}</span></div></header>
    <div className="run-facts-identity"><code>{run.id}</code><span>{t('版本 {{version}}', { version: run.version })}</span></div>
    {state.stale && <p className="run-facts-stale" role="status">{t('连接未同步，显示上次确认的记录')}</p>}
    <div className="run-facts-tabs" role="tablist" aria-label={t('任务记录')}>
      {tabs.map(({ id: name, label: text, icon: Icon }, index) => <button key={name} type="button" id={`${id}-${name}`}
        role="tab" aria-selected={tab === name} aria-controls={`${id}-panel`} tabIndex={tab === name ? 0 : -1}
        onClick={() => setTab(name)} onKeyDown={(event) => keyboard(event, index)}><Icon size={15} aria-hidden="true" />{t(text)}</button>)}
    </div>
    <div id={`${id}-panel`} role="tabpanel" aria-labelledby={`${id}-${tab}`} tabIndex={0} className="run-facts-body">
      {tab === 'overview' && <>
        <h3>{t('运行信息')}</h3><dl className="run-fact-details">
          <dt>{t('模型')}</dt><dd>{run.provider_id} / {run.model_id}</dd>
          <dt>{t('执行环境')}</dt><dd>{label(run.execution_mode)}</dd>
          <dt>{t('验证状态')}</dt><dd>{label(run.validation_status)}</dd>
          <dt>{t('已应用 / 已接收输入')}</dt><dd>{format(run.applied_input_seq)} / {format(run.received_input_seq)}</dd>
          <dt>{t('上下文版本')}</dt><dd>{format(run.context_revision)}</dd>
        </dl>
        {run.error_summary && <p>{run.error_summary}</p>}{run.recovery_reason && <p>{run.recovery_reason}</p>}
        <h3>{t('预算')}</h3><p className="run-fact-muted">{t('计量质量')}: {label(budget.measurement_quality)}</p>
        <div className="run-fact-table-scroll"><table><thead><tr><th scope="col">{t('预算项目')}</th><th scope="col">{t('已消耗')}</th><th scope="col">{t('已预留')}</th><th scope="col">{t('上限')}</th></tr></thead>
          <tbody>{([
            ['model_attempts', 'max_model_attempts', '模型请求'], ['tokens', 'max_total_tokens', 'Token'],
            ['graph_steps', 'max_graph_steps', '图步骤'], ['active_seconds', 'max_active_seconds', '活跃秒数'],
          ] as const).map(([usage, limit, text]) => <tr key={usage}><th scope="row">{t(text)}</th><td>{format(budget.consumed[usage])}</td><td>{format(budget.reserved[usage])}</td><td>{format(budget.limits[limit])}</td></tr>)}</tbody></table></div>
        <p className="run-fact-muted">{t('截止时间')}: <time dateTime={budget.deadline_at}>{budget.deadline_at}</time></p>
        <h3>{t('正式结果')}</h3>{result ? <Message message={result} /> : <p className="run-fact-muted">{t(run.result_message_id ? '正式结果未在当前消息页载入' : '尚无正式结果')}</p>}
      </>}
      {tab === 'messages' && <>{snapshot.messages.items.map((message) => <Message key={message.id} message={message} />)}
        {!snapshot.messages.items.length && <p>{t('暂无消息记录')}</p>}{more(snapshot.messages.next_cursor)}</>}
      {tab === 'tools' && <>{snapshot.tools.map((tool) => <article className="run-fact-item" key={tool.call_id}>
        <header><strong>{tool.tool_name} v{tool.tool_version}</strong><span>{label(tool.status)}</span></header>
        {tool.summary && <p>{tool.summary}</p>}<dl className="run-fact-details"><dt>{t('调用')}</dt><dd><code>{tool.call_id}</code></dd>
          <dt>{t('上下文版本')}</dt><dd>{tool.context_revision}</dd><dt>{t('依据输入序号')}</dt><dd>{tool.based_input_seq}</dd></dl>
      </article>)}{!snapshot.tools.length && <p>{t('暂无工具调用')}</p>}{more(snapshot.next_tools_cursor)}</>}
      {tab === 'changes' && <>{snapshot.changes.map((change) => <article className="run-fact-item" key={change.change_set_id}>
        <header><strong>{t('文件数：{{count}}', { count: change.file_count })}</strong><span>{label(change.status)}</span></header>
        {change.summary && <p>{change.summary}</p>}<dl className="run-fact-details"><dt>{t('变更集')}</dt><dd><code>{change.change_set_id}</code></dd>
          <dt>{t('调用')}</dt><dd><code>{change.call_id}</code></dd></dl>
      </article>)}{!snapshot.changes.length && <p>{t('暂无变更记录')}</p>}{more(snapshot.next_changes_cursor)}</>}
      {tab === 'validation' && <><p>{t('验证状态')}: {label(run.validation_status)}</p>
        {snapshot.validation_records.map((record) => <article className="run-fact-item" key={record.id}>
          <header><strong>{label(record.observed_result)}</strong><time dateTime={record.recorded_at}>{record.recorded_at}</time></header>
          <dl className="run-fact-details"><dt>{t('验证记录')}</dt><dd><code>{record.id}</code></dd>
            <dt>{t('调用')}</dt><dd><code>{record.call_id ?? t('无')}</code></dd><dt>{t('验证范围摘要')}</dt><dd><code>{record.scope_hash}</code></dd>
            <dt>{t('验证环境摘要')}</dt><dd><code>{record.environment_hash}</code></dd></dl>
        </article>)}{!snapshot.validation_records.length && <p className="run-fact-muted">{t('暂无验证记录')}</p>}{more(snapshot.next_validation_cursor)}</>}
    </div>
  </section>;
}
