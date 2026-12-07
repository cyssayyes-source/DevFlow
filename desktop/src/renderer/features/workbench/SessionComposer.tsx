import { useEffect, useRef, useSyncExternalStore } from 'react';
import { ArrowUp, RotateCcw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { RunStoreState } from '../../../shared/runProjection';
import type { WorkbenchSettings } from './types';
import { ModelSelector } from './ModelSelector';
import { RunActionsModel, runActionBlock } from './runActionsModel';
import { RetainedCommandNotice } from './RetainedCommandNotice';
import { GenerationConfigurationPanel } from './GenerationConfigurationPanel';
import type { GenerationConfigurationModel } from './generationConfigurationModel';
import { RunLimitPanel } from './RunLimitPanel';
import type { CreatedSend, GenerationSendModel } from './generationSendModel';
import type { SelectedMessageSource } from './sourceSelection';
import { MessageSourcesPanel } from './MessageSourcesPanel';

const emptySubscribe = () => () => {};
const emptyRevision = () => 0;

/** A running task and a new task share one input surface, with distinct submission contracts. */
export function SessionComposer({ sessionId, workspaceId, draft, onDraft, settings, onSettingsChange, onManageProviders,
  state, actions, controlAvailable, ready, error, configuration, configurationAvailable, generation, onCreated,
  sources = [], sourcesLocked = false, onRemoveSource = () => {} }: {
  sessionId: string; workspaceId: string; draft: string; onDraft: (text: string) => void; settings: WorkbenchSettings;
  onSettingsChange: (patch: Partial<WorkbenchSettings>) => void; onManageProviders: () => void;
  state: RunStoreState | null; actions: RunActionsModel | null; controlAvailable: boolean; ready: boolean; error: string;
  configuration: GenerationConfigurationModel | null; configurationAvailable: boolean;
  generation: GenerationSendModel | null; onCreated: (value: CreatedSend | null) => void;
  sources?: readonly SelectedMessageSource[]; sourcesLocked?: boolean; onRemoveSource?: (id: string | null) => void;
}) {
  const { t } = useTranslation();
  const input = useRef<HTMLTextAreaElement>(null);
  useSyncExternalStore(actions?.subscribe ?? emptySubscribe, actions?.revision ?? emptyRevision);
  useSyncExternalStore(generation?.subscribe ?? emptySubscribe, generation?.revision ?? emptyRevision);
  useEffect(() => { actions?.reconcile(state); }, [actions, state]);
  useEffect(() => { input.current?.focus(); }, [sessionId]);
  const run = state?.snapshot?.run;
  const entry = run && actions ? actions.view(run.id, 'guidance') : null;
  const active = Boolean(run && !['succeeded', 'failed', 'cancelled'].includes(run.status));
  // Keep an uncertain request visible even if the task finishes while its reply is in flight.
  const guidance = active || Boolean(entry?.sending || entry?.result?.outcome === 'unknown');
  const text = guidance ? entry?.draft ?? '' : draft;
  const locked = Boolean(entry?.sending || ['unknown', 'accepted'].includes(entry?.result?.outcome ?? ''));
  const blocked = guidance ? runActionBlock(state, 'guidance', controlAvailable) : generation?.block(settings.maxLoops) ?? (!generation ? 'GENERATION_UNAVAILABLE' : null);
  const sendPending = generation?.pending(workspaceId, sessionId);
  const submit = () => {
    if (guidance && actions && !locked && !blocked && text.trim()) void actions.submit(state, 'guidance', controlAvailable);
    else if (!guidance && generation && !blocked && text.trim()) void generation.send(text, settings.maxLoops, sources.map((item) => item.id)).then(onCreated);
  };
  const status = !ready ? '本地服务未连接，草稿已保留'
    : guidance ? state?.stale ? '正在重新连接，内容已保留' : '补充要求将发送给当前任务'
      : generation?.busy ? '正在处理发送' : blocked === 'GENERATION_LOOPS_REQUIRED' ? '请设置推理轮次上限'
        : blocked === 'GENERATION_RESOLVE_REQUIRED' ? '发送结果待核实' : blocked === 'GENERATION_RUN_ACTIVE' ? '此会话仍有未结束的任务'
          : blocked === 'GENERATION_RUN_REFRESH_REQUIRED' ? '任务已创建，正在刷新记录' : blocked ? '发送暂不可用，草稿已保留' : '草稿已保存';
  const result = entry?.result;
  return <div className="wb-session-composer">
    <form className="wb-server-draft" onSubmit={(event) => { event.preventDefault(); submit(); }}>
      <textarea ref={input} id="server-session-draft" aria-label={t(guidance ? '补充要求' : '任务说明')}
        value={text} maxLength={guidance ? 16_384 : 20_000} disabled={guidance && locked}
        onChange={(event) => { if (guidance && run) actions?.editGuidance(run.id, event.target.value); else onDraft(event.target.value); }}
        placeholder={t(guidance ? '补充要求，或调整当前任务的方向…' : '向 DevFlow 描述你的任务…')}
        onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); submit(); } }} />
      <footer>{guidance && run ? <span className="wb-running-model" title={`${run.provider_id} / ${run.model_id}`}>{run.provider_id} / {run.model_id}</span>
        : <div className="wb-generation-selection"><ModelSelector settings={settings} onChange={onSettingsChange} onManageProviders={onManageProviders} />
          {configuration && <GenerationConfigurationPanel model={configuration} settings={settings} onSettingsChange={onSettingsChange}
            available={configurationAvailable} sessionId={sessionId} />}
          <RunLimitPanel value={settings.maxLoops} onChange={(maxLoops) => onSettingsChange({ maxLoops })} sessionId={sessionId} />
          <MessageSourcesPanel messages={sources} sessionId={sessionId} disabled={sourcesLocked} onRemove={onRemoveSource} /></div>}
        <button className="wb-send" type="submit" disabled={Boolean(blocked) || locked || !text.trim()}
          title={t(blocked ? status : guidance ? '发送补充要求' : '发送')} aria-label={t(guidance ? '发送补充要求' : '发送')}><ArrowUp size={18} /></button>
      </footer>
    </form>
    <div className="wb-composer-meta" role="status"><span>{t(status)}</span></div>
    {!guidance && (sendPending || blocked === 'GENERATION_RESOLVE_REQUIRED' || generation?.code) && <div className="wb-composer-receipt" role="status">
      {!sendPending && blocked !== 'GENERATION_RESOLVE_REQUIRED' && <span>{t('尚未发送，草稿已保留')}</span>}
      {generation?.code && <code>{generation.code}</code>}
      <button className="wb-button" type="button" disabled={!configurationAvailable || generation?.busy}
        onClick={() => void generation?.resolve().then(onCreated)}><RotateCcw size={14} />{t('查询原发送结果')}</button>
    </div>}
    {(error || entry?.error) && <p className="wb-error" role="alert">{t(error || (entry?.error === 'GUIDANCE_EMPTY' ? '请输入引导内容' : entry?.error === 'GUIDANCE_TOO_LARGE' ? '引导超过大小限制，草稿已保留' : '待处理请求已达上限'))}</p>}
    {guidance && result && <div className="wb-composer-receipt" role="status">
      <span>{t(result.outcome === 'accepted' ? '已接收，等待任务状态更新' : result.outcome === 'unknown' ? '提交结果待确认，草稿已保留'
        : result.outcome === 'rejected' ? '请求被拒绝，草稿已保留' : '尚未发送，草稿已保留')}</span>
      {entry?.restored && result.outcome === 'unknown' && entry.attempt && <RetainedCommandNotice request={entry.attempt.request} />}
      {result.outcome === 'unknown' && <button className="wb-button" disabled={!controlAvailable || entry?.sending} onClick={() => void actions?.retryUnknown(state, 'guidance', controlAvailable)}><RotateCcw size={14} />{t('重试原请求')}</button>}
    </div>}
  </div>;
}
