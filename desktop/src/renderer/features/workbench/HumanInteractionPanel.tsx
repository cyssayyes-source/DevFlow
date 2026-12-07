import { useCallback, useEffect, useId, useState, useSyncExternalStore } from 'react';
import { Check, RotateCcw, Send, ShieldCheck, SkipForward, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { QuestionField } from '../../../shared/humanInteraction';
import type { RunStoreState } from '../../../shared/runProjection';
import type { ProjectionContentBridge } from '../../../shared/projectionContent';
import type { ApprovalReviewBridge } from '../../../shared/approvalReview';
import { ProjectionContentPanel } from './ProjectionContentPanel';
import { ApprovalReviewPanel } from './ApprovalReviewPanel';
import { ReviewLeaf } from './ReviewLeaf';
import { RetainedCommandNotice } from './RetainedCommandNotice';
import { HumanInteractionModel, interactionBlock, interactionKey, type DraftValue, type Interaction } from './humanInteractionModel';
import './HumanInteractionPanel.css';

const statusLabels: Record<string, string> = {
  preparing: '正在准备', pending: '等待处理', answered: '已回答', skipped: '已跳过', withdrawn: '已撤回', expired: '已过期',
  approved: '已批准', denied: '已拒绝', invalidated: '已失效', active: '运行中', requested: '正在暂停', paused: '已暂停',
};
const blockLabels: Record<string, string> = {
  BACKEND_UNAVAILABLE: '本地服务未连接', RUN_NOT_SELECTED: '当前任务已切换', RUN_SNAPSHOT_STALE: '连接已中断，正在核对最新状态',
  INTERACTION_CHANGED: '此交互当前不可提交',
};

function QuestionInput({ field, name, value, disabled, invalid, required, onChange }: {
  field: QuestionField; name: string; value: DraftValue | undefined; disabled: boolean; invalid: boolean; required: boolean;
  onChange: (value: DraftValue | undefined) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const describedBy = [field.description && `${id}-description`, invalid && `${id}-error`].filter(Boolean).join(' ') || undefined;
  return <fieldset className="hitl-field" disabled={disabled}>
    <legend>{field.title}{required && <span aria-label={t('必填')}> *</span>}</legend>
    {field.description && <p id={`${id}-description`}>{field.description}</p>}
    {field.type === 'string' && ('enum' in field && field.enum
      ? <div className="hitl-options hitl-choice-list" role="radiogroup" aria-label={field.title} aria-invalid={invalid} aria-describedby={describedBy}>
        {field.enum.map((option) => <label key={option}><input type="radio" name={`${id}-${name}`} checked={value === option}
          onChange={() => onChange(option)} />{option}</label>)}
      </div>
      : <textarea aria-label={field.title} aria-invalid={invalid} aria-describedby={describedBy} rows={3}
        value={typeof value === 'string' ? value : ''} onChange={(event) => onChange(event.target.value)} />)}
    {field.type === 'boolean' && <div className="hitl-options">
      {[true, false].map((choice) => <label key={String(choice)}><input type="radio" name={`${id}-${name}`} checked={value === choice}
        aria-invalid={invalid} onChange={() => onChange(choice)} />{t(choice ? '是' : '否')}</label>)}
    </div>}
    {field.type === 'array' && <><div className="hitl-options hitl-multiple">{field.items.enum.map((option) => <label key={option}>
      <input type="checkbox" checked={Array.isArray(value) && value.includes(option)} aria-invalid={invalid}
        onChange={(event) => { const selected: readonly string[] = Array.isArray(value) ? value : [];
          onChange(event.target.checked ? [...selected, option] : selected.filter((item) => item !== option)); }} />{option}
    </label>)}</div><button type="button" className="hitl-text" onClick={() => onChange([])}>{t('清空选择')}</button></>}
    {(field.type === 'number' || field.type === 'integer') && <input type="text" inputMode="decimal" aria-label={field.title}
      aria-invalid={invalid} aria-describedby={describedBy} value={typeof value === 'string' ? value : ''}
      onChange={(event) => onChange(event.target.value)} />}
    {(field.type === 'number' || field.type === 'integer') && <small>{t('范围：{{minimum}} 至 {{maximum}}', { minimum: field.minimum, maximum: field.maximum })}</small>}
    {!required && value !== undefined && <button type="button" className="hitl-text" onClick={() => onChange(undefined)}>{t('不提供此项')}</button>}
    {invalid && <p id={`${id}-error`} className="hitl-error" role="alert">{t('请检查此项的值和范围')}</p>}
  </fieldset>;
}

function InteractionBody({ target, state, model, available, contentBridge, reviewBridge }: {
  target: Interaction; state: RunStoreState; model: HumanInteractionModel; available: boolean;
  contentBridge?: ProjectionContentBridge; reviewBridge?: ApprovalReviewBridge;
}) {
  const { t } = useTranslation();
  const identity = JSON.stringify(target);
  const [verifiedIdentity, setVerifiedIdentity] = useState<string | null>(null);
  const onVerified = useCallback((verified: boolean) => {
    const selected = JSON.parse(identity) as Interaction;
    model.setApprovalVerified(selected, verified);
    setVerifiedIdentity(verified ? identity : null);
  }, [model, identity]);
  const approvalBridge = reviewBridge ?? (window.devflowDesktop?.readApprovalReview ? window.devflowDesktop : undefined);
  const entry = model.view(target);
  const block = interactionBlock(state, target, available);
  const locked = Boolean(block || entry.sending || ['unknown', 'accepted'].includes(entry.result?.outcome ?? '') || entry.errors.includes('$capacity'));
  const send = (action: 'submit' | 'skip' | 'approve' | 'deny') => { void model.submit(state, target, available, action); };
  const result = entry.result;
  return <section className="hitl-interaction" aria-label={t(target.kind === 'question' ? '问题回答' : '工具审批')}>
    <header><h3>{t(target.kind === 'question' ? '问题回答' : '工具审批')}</h3>
      <span>{t(statusLabels[target.value.status] ?? target.value.status)}</span></header>
    {target.kind === 'question' ? <form noValidate onSubmit={(event) => { event.preventDefault(); send('submit'); }}>
      <p className="hitl-prompt">{target.value.prompt}</p>
      <div className="hitl-fields">{Object.entries(target.value.response_schema.properties).map(([name, field]) => <QuestionInput
        key={name} name={name} field={field} value={entry.draft[name]} disabled={locked} invalid={entry.errors.includes(name)}
        required={target.value.response_schema.required.includes(name)} onChange={(value) => model.edit(target, name, value)} />)}</div>
      <footer>{target.value.allow_skip && <button type="button" className="wb-button" disabled={locked} onClick={() => send('skip')}>
        <SkipForward size={16} />{t('跳过问题')}</button>}
        <button type="submit" className="wb-button primary" disabled={locked}><Send size={16} />{t('提交回答')}</button></footer>
    </form> : <>
      <div className="hitl-tool"><ShieldCheck size={19} /><strong>{target.value.review.tool_name}</strong><span>v{target.value.review.tool_version}</span></div>
      <p className="hitl-prompt">{target.value.review.policy_summary}</p>
      <dl className="hitl-review"><dt>{t('工作目录')}</dt><dd><code>{target.value.review.cwd}</code></dd></dl>
      <h4>{t('权限范围')}</h4><ul className="hitl-permissions">{target.value.review.permissions.map((permission, index) => <li key={index}>
        <strong>{permission.capability}</strong><span>{permission.description}</span>
        <code>{permission.paths?.join('\n') ?? permission.scope}</code>
      </li>)}</ul>
      <h4>{t('调用参数')}</h4>{target.value.review.arguments_display.mode === 'inline'
        ? <dl className="hitl-review">{target.value.review.arguments_display.fields.map((field, index) => <div key={index}>
          <dt><code>{field.path}</code></dt><dd><ReviewLeaf value={field.value} /></dd></div>)}</dl>
        : approvalBridge ? <ApprovalReviewPanel approval={target.value} active={interactionBlock(state, target, true) === null}
          bridge={approvalBridge} onVerified={onVerified} />
          : <><ProjectionContentPanel runId={target.value.run_id} reference={target.value.review.arguments_display.content_ref} bridge={contentBridge} />
            <p className="hitl-warning">{t('引用参数审批暂不可用')}</p></>}
      <details><summary>{t('绑定记录')}</summary><dl className="hitl-review">
        <dt>{t('调用')}</dt><dd><code>{target.value.call_id}</code></dd>
        <dt>{t('审批绑定')}</dt><dd><code>{target.value.binding_hash}</code></dd>
        <dt>{t('参数摘要')}</dt><dd><code>{target.value.review.arguments_hash}</code></dd>
        <dt>{t('策略摘要')}</dt><dd><code>{target.value.review.execution_policy_digest}</code></dd>
        <dt>{t('脱敏策略')}</dt><dd><code>{target.value.review.redaction_policy_version}</code></dd>
      </dl></details>
      <footer><button type="button" className="wb-button" disabled={locked} onClick={() => send('deny')}><X size={16} />{t('拒绝')}</button>
        <button type="button" className="wb-button primary" disabled={locked || (target.value.review.arguments_display.mode !== 'inline' && verifiedIdentity !== identity)}
          onClick={() => send('approve')}><Check size={16} />{t('批准此次调用')}</button></footer>
    </>}
    {target.value.expires_at && <p className="hitl-expiry">{t('截止时间')} <time dateTime={target.value.expires_at}>{target.value.expires_at}</time></p>}
    {block && <p role="status" className="hitl-warning">{t(blockLabels[block])}</p>}
    {entry.errors.includes('$size') && <p role="alert" className="hitl-error">{t('回答超过大小限制，草稿已保留')}</p>}
    {entry.errors.includes('$capacity') && <p role="alert" className="hitl-error">{t('待处理草稿已达上限')}</p>}
    {entry.sending && <p role="status">{t('正在提交')}</p>}
    {!entry.sending && result && <div role="status" className="hitl-result">
      {entry.restored && result.outcome === 'unknown' && entry.attempt && <RetainedCommandNotice request={entry.attempt.request} />}
      <span>{t(result.outcome === 'accepted' ? '已接收，等待任务状态更新'
        : result.outcome === 'unknown' ? '提交结果待确认，草稿已保留'
          : result.outcome === 'rejected' ? '请求被拒绝，草稿已保留' : '尚未发送，草稿已保留')}</span>
      {result.outcome === 'unknown' && <button className="wb-button" disabled={!available} onClick={() => void model.retry(state, target, available)}>
        <RotateCcw size={15} />{t('重试原请求')}</button>}
    </div>}
  </section>;
}

/** Receives only main-validated projections; the caller owns model lifetime across panel navigation. */
export function HumanInteractionPanel({ state, model, controlAvailable, contentBridge, reviewBridge }: {
  state: RunStoreState | null; model: HumanInteractionModel; controlAvailable: boolean;
  contentBridge?: ProjectionContentBridge; reviewBridge?: ApprovalReviewBridge;
}) {
  const { t } = useTranslation();
  useSyncExternalStore(model.subscribe, model.revision, model.revision);
  useEffect(() => { model.reconcile(state); }, [model, state]);
  if (!state?.snapshot) return null;
  const { snapshot } = state;
  const targets: Interaction[] = [];
  if (snapshot.question) targets.push({ kind: 'question', value: snapshot.question });
  if (snapshot.approval) targets.push({ kind: 'approval', value: snapshot.approval });
  for (const uncertain of model.uncertain(state.selection.runId)) {
    if (!targets.some((target) => interactionKey(target) === interactionKey(uncertain))) targets.push(uncertain);
  }
  if (!targets.length) return null;
  return <div className="hitl-panel">{snapshot.run.pause_status !== 'active' && <div className="hitl-pause" role="status">{t(statusLabels[snapshot.run.pause_status])}</div>}
    {targets.map((target) => {
      const entry = model.view(target);
      const pending = ['preparing', 'pending'].includes(target.value.status) || entry.sending || entry.result?.outcome === 'unknown';
      if (pending) return <InteractionBody key={interactionKey(target)} target={target} state={state} model={model}
        available={controlAvailable} contentBridge={contentBridge} reviewBridge={reviewBridge} />;
      return <details className="hitl-completed" key={interactionKey(target)}><summary><Check size={14} />
        <span>{t(target.kind === 'question' ? '问题回答' : '工具审批')}</span><span>{t(statusLabels[target.value.status] ?? target.value.status)}</span>
      </summary><p>{target.kind === 'question' ? target.value.prompt : target.value.review.policy_summary}</p>
        {target.kind === 'approval' && <p><strong>{target.value.review.tool_name}</strong> <code>{target.value.review.cwd}</code></p>}
      </details>;
    })}
  </div>;
}
