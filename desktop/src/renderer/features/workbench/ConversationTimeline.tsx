import { useEffect, useMemo, useRef, useSyncExternalStore } from 'react';
import { RefreshCw } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { MessageView, RunStoreState } from '../../../shared/runProjection';
import type { GenerationSendModel } from './generationSendModel';
import { ConversationHistoryModel, type ConversationHistoryBridge } from './conversationHistoryModel';
import { ConversationTurn, PendingConversationTurn } from './ConversationTurn';
import type { SourceSelection } from './RunFactsPanel';

export function ConversationTimeline({ bridge, sessionId, workspaceId, state, generation, available, sourceSelection, onInspect }: {
  bridge: ConversationHistoryBridge; sessionId: string; workspaceId: string; state: RunStoreState | null;
  generation: GenerationSendModel; available: boolean;
  sourceSelection?: Omit<SourceSelection, 'toggle'> & { toggle: (message: MessageView, state: RunStoreState | null) => void };
  onInspect: (state: RunStoreState | null) => void;
}) {
  const { t } = useTranslation();
  const model = useMemo(() => new ConversationHistoryModel(bridge, sessionId, workspaceId), [bridge, sessionId, workspaceId]);
  const history = useSyncExternalStore(model.subscribe, model.snapshot);
  const resultRefresh = useRef<string | null>(null);
  useEffect(() => { if (available) void model.load(); return () => model.cancel(); }, [model, available]);
  useEffect(() => { if (state) model.remember(state); }, [model, state]);
  useEffect(() => {
    const resultId = state?.snapshot?.run.result_message_id;
    if (!available || !resultId || history.loading || history.error
      || state?.snapshot?.messages.items.some((message) => message.id === resultId)
      || history.messages.some((message) => message.id === resultId)) return;
    if (history.next) { void model.load('next'); return; }
    // A final result may have been appended after the last loaded session page.
    if (resultRefresh.current !== resultId) { resultRefresh.current = resultId; void model.load(); }
  }, [model, available, state, history]);
  const groups = new Map<string, MessageView[]>();
  for (const message of history.messages) {
    if (message.run_id === null) continue;
    const items = groups.get(message.run_id) ?? []; items.push(message); groups.set(message.run_id, items);
  }
  for (const id of history.runs.keys()) if (!groups.has(id)) groups.set(id, []);
  if (state && !groups.has(state.selection.runId)) groups.set(state.selection.runId, []);
  const send = generation.localSend(workspaceId, sessionId);
  const pending = send && (send.phase !== 'created' || !groups.has(send.runId!));
  return <div className="conversation-timeline" aria-label={t('会话消息')}>
    {history.error && <div className="wb-catalog-alert" role="status"><span>{t(history.error === 'CONVERSATION_HISTORY_LIMIT' ? '已达到本页历史上限' : '部分历史记录未同步')}</span>
      <button type="button" className="wb-icon" aria-label={t('刷新会话记录')} title={t('刷新会话记录')} disabled={!available || history.loading} onClick={() => void model.load()}><RefreshCw size={16} /></button></div>}
    {[...groups].map(([runId, messages]) => {
      const value = state?.selection.runId === runId ? state : history.runs.get(runId) ?? null;
      const display = value && !available ? { ...value, stale: true } : value;
      return <ConversationTurn key={runId} state={display} messages={messages} fallbackText={send?.runId === runId ? send.text : undefined}
        sourceSelection={sourceSelection ? { ...sourceSelection, toggle: (message) => sourceSelection.toggle(message, display) } : undefined}
        onInspect={() => onInspect(display)} />;
    })}
    {history.next && <button type="button" className="wb-button conversation-load" disabled={!available || history.loading} onClick={() => void model.load('next')}>{t('继续读取会话记录')}</button>}
    {history.loading && <p className="run-fact-muted" role="status">{t('正在读取会话记录')}</p>}
    {pending && <PendingConversationTurn send={send} />}
    {!groups.size && !pending && !history.loading && !history.error && <p className="run-fact-muted">{t('从这里开始')}</p>}
  </div>;
}
