import type { MessageView, RunStoreState } from '../../../shared/runProjection.js';

export interface SelectedMessageSource {
  readonly id: string;
  readonly runId: string | null;
  readonly version: number;
  readonly role: 'user' | 'assistant';
  readonly preview: string;
}
export interface SessionSources { readonly sessionId: string; readonly messages: readonly SelectedMessageSource[] }
export const sourceSelectionKey = 'devflow.workbench.message-sources.v1';
export const sourceSelectionLimit = 100;
const validId = (value: unknown): value is string => typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(value);

/** Display eligibility only. The original prepare/confirm transaction remains authoritative. */
export function selectableMessage(message: MessageView, state: RunStoreState | null): boolean {
  const run = state?.snapshot?.run;
  if (!run || state?.stale || state?.selection.runId !== run.id || state.selection.sessionId !== run.session_id
    || state.selection.workspaceId !== run.workspace_id || message.status !== 'final' || message.usage_class === 'superseded'
    || message.run_id !== run.id || message.source_input_entry_id !== null) return false;
  if (message.role === 'assistant') return message.usage_class === 'run_result' && run.result_message_id === message.id
    && ['succeeded', 'failed', 'cancelled'].includes(run.status);
  return message.source_model_step_id === null && message.source_attempt_id === null;
}

export function selectedMessage(message: MessageView): SelectedMessageSource {
  return { id: message.id, runId: message.run_id, version: message.version, role: message.role,
    preview: [...(message.content ?? '').replace(/\s+/gu, ' ').trim()].slice(0, 160).join('') };
}

export function readSourceSelections(value: string | null): readonly SessionSources[] {
  if (value === null) return [];
  if (value.length > 1_000_000) throw new Error('SOURCE_STORAGE_INVALID');
  const entries: unknown = JSON.parse(value);
  if (!Array.isArray(entries) || entries.length > 100) throw new Error('SOURCE_STORAGE_INVALID');
  const sessions = new Set<string>();
  for (const entry of entries) {
    if (!entry || typeof entry !== 'object' || Array.isArray(entry) || Object.keys(entry).length !== 2
      || !validId(entry.sessionId) || sessions.has(entry.sessionId) || !Array.isArray(entry.messages)
      || entry.messages.length > sourceSelectionLimit) throw new Error('SOURCE_STORAGE_INVALID');
    sessions.add(entry.sessionId);
    const ids = new Set<string>();
    for (const message of entry.messages) {
      if (!message || typeof message !== 'object' || Array.isArray(message) || Object.keys(message).length !== 5
        || !validId(message.id) || ids.has(message.id) || (message.runId !== null && !validId(message.runId))
        || !Number.isSafeInteger(message.version) || message.version < 1 || !['user', 'assistant'].includes(message.role)
        || typeof message.preview !== 'string' || message.preview.includes('\0') || [...message.preview].length > 160)
        throw new Error('SOURCE_STORAGE_INVALID');
      ids.add(message.id);
    }
  }
  return entries;
}

export function updateSourceSelection(entries: readonly SessionSources[], sessionId: string,
  messages: readonly SelectedMessageSource[]): readonly SessionSources[] {
  const next = [...entries.filter((entry) => entry.sessionId !== sessionId), ...(messages.length ? [{ sessionId, messages }] : [])];
  return readSourceSelections(JSON.stringify(next));
}
