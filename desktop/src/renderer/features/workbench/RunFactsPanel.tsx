import { useEffect, useId, useMemo, useState, useSyncExternalStore, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Activity, ChevronFirst, ChevronRight, FileCheck2, Files, GitCompareArrows, ListOrdered, MessagesSquare, RefreshCw, Terminal } from 'lucide-react';
import type { InputEntryView, MessageView, RunStoreState, ValidationRecordView } from '../../../shared/runProjection';
import type { RunCollection, RunPageBridge } from '../../../shared/runPages';
import type { ProjectionContentBridge } from '../../../shared/projectionContent';
import { ProjectionContentPanel } from './ProjectionContentPanel';
import { RunArtifactList } from './RunArtifactList';
import { emptyPageState, RunPageModel } from './runPageModel';
import { selectableMessage } from './sourceSelection';
import { ConversationBody } from './ConversationBody';
import './RunFactsPanel.css';

const labels: Readonly<Record<string, string>> = {
  queued: '排队中', running: '运行中', waiting_input: '等待回答', waiting_approval: '等待审批',
  recovering: '恢复中', recovery_required: '需要恢复处理', cancelling: '正在取消', cancelled: '已取消',
  succeeded: '已成功', failed: '失败', active: '未暂停', requested: '暂停请求中', paused: '已暂停',
  passed: '验证通过', not_run: '未执行验证', inconclusive: '验证无定论', planned: '已计划', started: '已启动',
  denied: '已拒绝', unknown: '未知', applying: '应用中', applied: '已应用', partial: '部分完成',
  measured: '已测量', estimated: '估算', process: '过程记录', run_result: '正式结果', superseded: '已被替代',
  draft: '草稿', final: '已定稿', controlled_local: '受控本机', isolated: '隔离执行',
  received: '已接收', not_applied: '未应用', guidance: '运行中引导', answer: '问题回答', submitted: '已提交', skipped: '已跳过',
};
const tabs = [
  { id: 'overview', label: '概览', icon: Activity }, { id: 'messages', label: '消息', icon: MessagesSquare },
  { id: 'inputs', label: '输入历史', icon: ListOrdered },
  { id: 'tools', label: '工具调用', icon: Terminal }, { id: 'changes', label: '变更记录', icon: GitCompareArrows },
  { id: 'validation', label: '验证记录', icon: FileCheck2 },
  { id: 'currentValidation', label: '当前适用性', icon: FileCheck2 },
  { id: 'artifacts', label: '产物', icon: Files },
] as const;
export type RunFactCollection = typeof tabs[number]['id'];
type Tab = RunFactCollection;
const emptySubscribe = () => () => {};
const emptySnapshot = () => emptyPageState;

export interface SourceSelection {
  readonly ids: readonly string[]; readonly disabled: boolean; readonly toggle: (message: MessageView) => void;
}
export function ConversationMessage({ message, contentBridge, source, diagnostics = true }: {
  message: MessageView; contentBridge?: ProjectionContentBridge;
  source?: { checked: boolean; disabled: boolean; toggle: () => void };
  diagnostics?: boolean;
}) {
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);
  return <article className={`run-fact-message run-chat-message ${message.role === 'user' ? 'is-user' : 'is-assistant'}`} aria-label={t(labels[message.usage_class])}>
    <header><strong>{message.role === 'user' ? t('用户') : 'DevFlow'}</strong>{message.status !== 'final' && <span>{t(labels[message.status])}</span>}</header>
    {message.content !== undefined ? <ConversationBody text={message.content} markdown={message.role === 'assistant' && message.usage_class === 'run_result'} />
      : message.run_id && message.content_ref && message.content_hash
        ? <details onToggle={(event) => setExpanded(event.currentTarget.open)}><summary>{t('查看正文')}</summary>
          {expanded && <ProjectionContentPanel runId={message.run_id} bridge={contentBridge} reference={{
            artifact_id: message.content_ref, sha256: message.content_hash, classification: 'redacted_projection', total_code_points: message.content_offset }} />}
        </details> : <p className="run-fact-muted">{t('正文以引用保存，当前页面未载入')}</p>}
    {message.partial_reason && <p>{message.partial_reason}</p>}
    {message.superseded_reason && <p>{message.superseded_reason}</p>}
    {source && <label className="run-message-source"><input type="checkbox" checked={source.checked} disabled={source.disabled}
      onChange={source.toggle} />{t('用于下一任务')}</label>}
    {diagnostics && <details><summary>{t('消息来源')}</summary><dl className="run-fact-details">
      <dt>{t('消息')}</dt><dd><code>{message.id}</code></dd>
      <dt>{t('上下文版本')}</dt><dd>{message.context_revision ?? t('无')}</dd>
      <dt>{t('依据输入序号')}</dt><dd>{message.based_input_seq ?? t('无')}</dd>
      <dt>{t('模型步骤')}</dt><dd><code>{message.source_model_step_id ?? t('无')}</code></dd>
      <dt>{t('模型请求')}</dt><dd><code>{message.source_attempt_id ?? t('无')}</code></dd>
      <dt>{t('输入记录')}</dt><dd><code>{message.source_input_entry_id ?? t('无')}</code></dd>
      {message.content_ref && <><dt>{t('正文引用')}</dt><dd><code>{message.content_ref}</code></dd></>}
      {message.content_hash && <><dt>{t('正文摘要')}</dt><dd><code>{message.content_hash}</code></dd></>}
    </dl></details>}
  </article>;
}
const Message = ConversationMessage;

function InputEntry({ entry }: { entry: InputEntryView }) {
  const { t } = useTranslation();
  return <article className="run-fact-message" aria-label={t(labels[entry.kind])}>
    <header><strong>#{entry.input_seq} {t(labels[entry.kind])}</strong><span>{t(labels[entry.status])}</span></header>
    {entry.kind === 'guidance' ? <pre tabIndex={0}>{entry.text}</pre>
      : <><p>{t(labels[entry.disposition])}</p>{entry.disposition === 'submitted' && <pre tabIndex={0}>{JSON.stringify(entry.values, null, 2)}</pre>}</>}
    {entry.status === 'not_applied' && <p>{entry.not_applied_reason}</p>}
    <details><summary>{t('输入来源')}</summary><dl className="run-fact-details">
      <dt>{t('输入记录')}</dt><dd><code>{entry.id}</code></dd>
      <dt>{t('消息')}</dt><dd><code>{entry.message_id}</code></dd>
      <dt>{t('接收时间')}</dt><dd><time dateTime={entry.received_at}>{entry.received_at}</time></dd>
      <dt>{t('输入摘要')}</dt><dd><code>{entry.payload_hash}</code></dd>
      {entry.kind === 'answer' && <><dt>{t('问题')}</dt><dd><code>{entry.question_id}</code></dd>
        <dt>{t('问题版本')}</dt><dd>{entry.question_revision}</dd></>}
    </dl></details>
  </article>;
}

function ValidationRecords({ records }: { records: readonly ValidationRecordView[] }) {
  const { t } = useTranslation();
  return <>{records.map((record) => <article className="run-fact-item" key={record.id}>
    <header><strong>{t(labels[record.observed_result])}</strong><time dateTime={record.recorded_at}>{record.recorded_at}</time></header>
    <dl className="run-fact-details"><dt>{t('验证记录')}</dt><dd><code>{record.id}</code></dd>
      <dt>{t('调用')}</dt><dd><code>{record.call_id ?? t('无')}</code></dd><dt>{t('验证范围摘要')}</dt><dd><code>{record.scope_hash}</code></dd>
      <dt>{t('验证环境摘要')}</dt><dd><code>{record.environment_hash}</code></dd></dl>
  </article>)}{!records.length && <p className="run-fact-muted">{t('暂无验证记录')}</p>}</>;
}

/** Read-only display of main-validated facts. A summary never proves execution or validation. */
export function RunFactsPanel({ state, pageBridge, contentBridge, artifactsAvailable = false, validationAvailable = false, sourceSelection, collection, snapshotOnly = false }: {
  state: RunStoreState | null; pageBridge?: RunPageBridge; contentBridge?: ProjectionContentBridge;
  artifactsAvailable?: boolean; validationAvailable?: boolean;
  sourceSelection?: SourceSelection;
  collection?: RunFactCollection;
  snapshotOnly?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const id = useId();
  const [selectedTab, setTab] = useState<Tab>('messages');
  const [detailsOpen, setDetailsOpen] = useState(false);
  const requestedTab = collection ?? selectedTab;
  const tab = (requestedTab === 'artifacts' && !artifactsAvailable) || (requestedTab === 'currentValidation' && !validationAvailable) ? 'overview' : requestedTab;
  const availableTabs = tabs.filter((item) => (item.id !== 'artifacts' || artifactsAvailable) && (item.id !== 'currentValidation' || validationAvailable));
  const source = state?.snapshot?.run;
  const bridge = pageBridge ?? window.devflowDesktop;
  const pages = useMemo(() => !snapshotOnly && bridge && source && tab !== 'overview' && !state?.stale
    ? new RunPageModel(bridge, { runId: source.id, version: source.version, sequence: source.last_event_seq, collection: tab }) : null,
  [bridge, source?.id, source?.version, source?.last_event_seq, tab, state?.stale, state?.selection, snapshotOnly]);
  const pageState = useSyncExternalStore(pages?.subscribe ?? emptySubscribe, pages?.snapshot ?? emptySnapshot, emptySnapshot);
  useEffect(() => {
    let active = true;
    if (tab === 'artifacts' || tab === 'currentValidation') queueMicrotask(() => { if (active) void pages?.load('first'); });
    return () => { active = false; pages?.cancel(); };
  }, [pages, tab]);
  if (!state?.snapshot) return <div className="run-facts" role="status">{t(state?.connection === 'blocked' ? '任务记录暂不可用' : '等待任务快照')}</div>;
  const { snapshot } = state;
  const { run, budget, accounting } = snapshot;
  const page = pageState.value;
  const messages = page?.collection === 'messages' ? page.items : snapshot.messages.items;
  const inputs = page?.collection === 'inputs' ? page.items : snapshot.inputs.items;
  const tools = page?.collection === 'tools' ? page.items : snapshot.tools;
  const changes = page?.collection === 'changes' ? page.items : snapshot.changes;
  const validation = page?.collection === 'validation' ? page.items : snapshot.validation_records;
  const current = page?.collection === 'currentValidation' && !pageState.loading ? page : null;
  const format = (value: number) => new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 2 }).format(value);
  const label = (value: string) => t(labels[value] ?? value);
  const result = snapshot.messages.items.find((message) => message.id === run.result_message_id && message.usage_class === 'run_result');
  const sourceOption = (message: MessageView) => {
    const checked = sourceSelection?.ids.includes(message.id) ?? false;
    return sourceSelection && (checked || selectableMessage(message, state)) ? {
      checked, disabled: sourceSelection.disabled, toggle: () => sourceSelection.toggle(message),
    } : undefined;
  };
  const cursors = { messages: snapshot.messages.next_cursor, tools: snapshot.next_tools_cursor,
    changes: snapshot.next_changes_cursor, validation: snapshot.next_validation_cursor, inputs: snapshot.inputs.next_after_input_seq,
    artifacts: null, currentValidation: null };
  const hasMore = (collection: RunCollection) => page?.collection === collection ? page.hasMore : cursors[collection] !== null;
  const more = (collection: RunCollection) => hasMore(collection) ? <p className="run-fact-muted">{t('当前快照之外还有记录')}</p> : null;
  const keyboard = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const next = event.key === 'ArrowRight' ? (index + 1) % availableTabs.length : event.key === 'ArrowLeft' ? (index + availableTabs.length - 1) % availableTabs.length
      : event.key === 'Home' ? 0 : event.key === 'End' ? availableTabs.length - 1 : null;
    if (next === null) return;
    event.preventDefault();
    setTab(availableTabs[next].id);
    document.getElementById(`${id}-${availableTabs[next].id}`)?.focus();
  };
  return <section className="run-facts" aria-label={t('任务记录')}>
    {!collection && <header className="run-facts-header"><h2>{t('消息')}</h2><div><span>{label(run.status)}</span>{run.pause_status !== 'active' && <span>{label(run.pause_status)}</span>}</div></header>}
    {state.stale && <p className="run-facts-stale" role="status">{t('连接未同步，显示上次确认的记录')}</p>}
    {!collection && <div className="run-facts-conversation">
      {snapshot.messages.items.filter((message) => message.role === 'user' || message.id === result?.id).map((message) => <Message key={message.id} message={message} contentBridge={contentBridge} source={sourceOption(message)} />)}
      {!snapshot.messages.items.length && <p className="run-fact-muted">{t('当前页无消息记录')}</p>}
      {run.error_summary && <p className="run-facts-stale">{run.error_summary}</p>}
    </div>}
    <details className="run-facts-diagnostics" open={collection ? true : undefined} onToggle={(event) => setDetailsOpen(event.currentTarget.open)}>
    <summary hidden={Boolean(collection)}>{t('任务详情')}{!detailsOpen && snapshot.messages.next_cursor !== null && <span>{t('更多消息')}</span>}</summary>
    <details><summary>{t('标识与版本')}</summary>
    <div className="run-facts-identity"><code>{run.id}</code><span>{t('版本 {{version}}', { version: run.version })}</span></div>
    </details>
    {!collection && <div className="run-facts-tabs" role="tablist" aria-label={t('任务记录')}>
      {availableTabs.map(({ id: name, label: text, icon: Icon }, index) => <button key={name} type="button" id={`${id}-${name}`}
        role="tab" aria-selected={tab === name} aria-controls={`${id}-panel`} tabIndex={tab === name ? 0 : -1}
        onClick={() => setTab(name)} onKeyDown={(event) => keyboard(event, index)}><Icon size={15} aria-hidden="true" />{t(text)}</button>)}
    </div>}
    <div id={`${id}-panel`} role={collection ? undefined : 'tabpanel'} aria-labelledby={collection ? undefined : `${id}-${tab}`} tabIndex={0} className="run-facts-body">
      {tab === 'overview' && <>
        <h3>{t('运行信息')}</h3><dl className="run-fact-details">
          <dt>{t('模型')}</dt><dd>{run.provider_id} / {run.model_id}</dd>
          <dt>{t('执行环境')}</dt><dd>{label(run.execution_mode)}</dd>
          <dt>{t('历史验证状态')}</dt><dd>{label(run.validation_status)}</dd>
          <dt>{t('已应用 / 已接收输入')}</dt><dd>{format(run.applied_input_seq)} / {format(run.received_input_seq)}</dd>
          <dt>{t('上下文版本')}</dt><dd>{format(run.context_revision)}</dd>
        </dl>
        {run.error_summary && <p>{run.error_summary}</p>}{run.recovery_reason && <p>{run.recovery_reason}</p>}
        {accounting && <>
          <h3>{t('执行用量')}</h3><p className="run-fact-muted">{t('计量质量')}: {label(accounting.measurement_quality)}</p>
          <dl className="run-fact-details">
            <dt>{t('已用推理轮次 / 上限')}</dt><dd>{format(accounting.consumed.logical_steps)} / {format(accounting.limits.max_loops)}</dd>
            <dt>{t('模型请求')}</dt><dd>{format(accounting.consumed.model_attempts)}</dd>
            <dt>{t('图步骤')}</dt><dd>{format(accounting.consumed.graph_steps)}</dd>
          </dl>
          <div className="run-fact-table-scroll"><table><thead><tr><th scope="col">{t('用量项目')}</th><th scope="col">{t('已消耗')}</th><th scope="col">{t('已预留')}</th></tr></thead>
            <tbody>{([['tokens', 'Token'], ['active_seconds', '活跃秒数']] as const).map(([key, text]) => <tr key={key}>
              <th scope="row">{t(text)}</th><td>{format(accounting.consumed[key])}</td><td>{format(accounting.reserved[key])}</td>
            </tr>)}</tbody></table></div>
        </>}
        {budget && <><h3>{t('预算')}</h3><p className="run-fact-muted">{t('计量质量')}: {label(budget.measurement_quality)}</p>
        <div className="run-fact-table-scroll"><table><thead><tr><th scope="col">{t('预算项目')}</th><th scope="col">{t('已消耗')}</th><th scope="col">{t('已预留')}</th><th scope="col">{t('上限')}</th></tr></thead>
          <tbody>{([
            ['model_attempts', 'max_model_attempts', '模型请求'], ['tokens', 'max_total_tokens', 'Token'],
            ['graph_steps', 'max_graph_steps', '图步骤'], ['active_seconds', 'max_active_seconds', '活跃秒数'],
          ] as const).map(([usage, limit, text]) => <tr key={usage}><th scope="row">{t(text)}</th><td>{format(budget.consumed[usage])}</td><td>{format(budget.reserved[usage])}</td><td>{format(budget.limits[limit])}</td></tr>)}</tbody></table></div>
        <dl className="run-fact-details">
          <dt>{t('每步骤请求上限')}</dt><dd>{format(budget.limits.max_attempts_per_step)}</dd>
          <dt>{t('单次输出 Token 上限')}</dt><dd>{format(budget.limits.max_output_tokens_per_attempt)}</dd>
          <dt>{t('截止时长（秒）')}</dt><dd>{format(budget.limits.deadline_seconds)}</dd>
        </dl>
        <p className="run-fact-muted">{t('截止时间')}: <time dateTime={budget.deadline_at}>{budget.deadline_at}</time></p></>}
        <h3>{t('正式结果')}</h3>{result ? <Message key={result.id} message={result} contentBridge={contentBridge} source={sourceOption(result)} /> : <p className="run-fact-muted">{t(run.result_message_id ? '正式结果未在当前消息页载入' : '尚无正式结果')}</p>}
      </>}
      {tab === 'messages' && <>{messages.map((message) => <Message key={message.id} message={message} contentBridge={contentBridge} source={sourceOption(message)} />)}
        {!messages.length && <p>{t('当前页无消息记录')}</p>}{more('messages')}</>}
      {tab === 'inputs' && <><p className="run-fact-muted">{t('已应用 / 已接收输入')}: {format(run.applied_input_seq)} / {format(run.received_input_seq)}</p>
        {inputs.map((entry) => <InputEntry key={entry.id} entry={entry} />)}
        {!inputs.length && <p>{t('当前页无输入记录')}</p>}{more('inputs')}</>}
      {tab === 'tools' && <>{tools.map((tool) => <article className="run-fact-item" key={tool.call_id}>
        <header><strong>{tool.tool_name} v{tool.tool_version}</strong><span>{label(tool.status)}</span></header>
        {tool.summary && <p>{tool.summary}</p>}<dl className="run-fact-details"><dt>{t('调用')}</dt><dd><code>{tool.call_id}</code></dd>
          <dt>{t('上下文版本')}</dt><dd>{tool.context_revision}</dd><dt>{t('依据输入序号')}</dt><dd>{tool.based_input_seq}</dd></dl>
      </article>)}{!tools.length && <p>{t('暂无工具调用')}</p>}{more('tools')}</>}
      {tab === 'changes' && <>{changes.map((change) => <article className="run-fact-item" key={change.change_set_id}>
        <header><strong>{t('文件数：{{count}}', { count: change.file_count })}</strong><span>{label(change.status)}</span></header>
        {change.summary && <p>{change.summary}</p>}<dl className="run-fact-details"><dt>{t('变更集')}</dt><dd><code>{change.change_set_id}</code></dd>
          <dt>{t('调用')}</dt><dd><code>{change.call_id}</code></dd></dl>
      </article>)}{!changes.length && <p>{t('暂无变更记录')}</p>}{more('changes')}</>}
      {tab === 'validation' && <><p>{t('历史验证状态')}: {label(run.validation_status)}</p>
        <ValidationRecords records={validation} />{more('validation')}</>}
      {tab === 'currentValidation' && <section aria-label={t('当前适用性')}>
        <p className="run-fact-muted">{t('历史验证状态')}: {label(run.validation_status)}</p>
        {current ? <><dl className="run-fact-details">
          <dt>{t('当前验证状态')}</dt><dd>{label(current.applicability.current_validation_status)}</dd>
          <dt>{t('观察时间')}</dt><dd><time dateTime={current.applicability.as_of}>{current.applicability.as_of}</time></dd>
          <dt>{t('当前范围摘要')}</dt><dd><code>{current.applicability.scope_hash ?? t('无')}</code></dd>
          <dt>{t('当前环境摘要')}</dt><dd><code>{current.applicability.environment_hash ?? t('无')}</code></dd>
        </dl>{current.applicability.reasons.length > 0 && <><h3>{t('判定原因')}</h3>
          <ul>{current.applicability.reasons.map((reason, index) => <li key={index}><p>{reason}</p></li>)}</ul></>}
          <h3>{t('本页验证依据')}</h3><ValidationRecords records={current.items} /></>
          : <p role="status" className="run-fact-muted">{t(state.stale || pageState.error === 'RUN_PAGE_UNAVAILABLE'
            ? '当前适用性暂不可用' : pageState.error ? '记录读取失败' : '正在读取记录')}</p>}
      </section>}
      {tab === 'artifacts' && (page?.collection === 'artifacts'
        ? <>{page.items.length ? <RunArtifactList key={`${run.id}:${run.version}:${run.last_event_seq}:${page.page}`} runId={run.id} items={page.items} contentBridge={contentBridge} />
          : <p className="run-fact-muted">{t('暂无产物')}</p>}</>
        : <p className="run-fact-muted">{t(state.stale ? '连接未同步，显示上次确认的记录' : pageState.error ? '记录读取失败' : '正在读取记录')}</p>)}
      {snapshotOnly && <p className="run-fact-muted">{t('历史详情仅显示已读取快照')}</p>}
      {tab !== 'overview' && !snapshotOnly && <footer className="run-facts-pagination">
        {(tab === 'artifacts' || tab === 'currentValidation') && <button type="button" aria-label={t('刷新列表')} title={t('刷新列表')} disabled={!pages || pageState.loading}
          onClick={() => void pages?.load('first')}><RefreshCw size={16} /></button>}
        <button type="button" aria-label={t('返回第一页')} title={t('返回第一页')} disabled={!pages || pageState.loading || !page?.page}
          onClick={() => void pages?.load('first')}><ChevronFirst size={17} /></button>
        <span>{t('第 {{page}} 页', { page: (page?.page ?? 0) + 1 })}</span>
        <button type="button" aria-label={t('下一页')} title={t('下一页')} disabled={!pages || pageState.loading || !hasMore(tab)}
          onClick={() => void pages?.load('next')}><ChevronRight size={17} /></button>
        {pageState.loading && <span role="status">{t('正在读取记录')}</span>}
        {pageState.error && <span role="status">{t(pageState.error === 'RUN_PAGE_CHANGED' ? '记录已变化，等待最新快照' : '记录读取失败')}</span>}
      </footer>}
    </div>
    </details>
  </section>;
}
