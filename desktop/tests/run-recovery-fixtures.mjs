import { codec } from './human-interaction-fixtures.mjs';
import { runActionState } from './run-actions-fixtures.mjs';

export function recoveryState() {
  const state = runActionState('recovery_required', 'paused');
  state.snapshot.run.recovery_reason = 'Process outcome needs assessment <img src=x onerror="window.injected=true">';
  state.snapshot.tools = [{ call_id: 'call_unknown', tool_name: 'native.execute_process', tool_version: 1,
    status: 'unknown', context_revision: 0, based_input_seq: 0, summary: 'No verified complete result; user changes may exist.' },
  { call_id: 'call_started', tool_name: 'native.apply_patch', tool_version: 1,
    status: 'started', context_revision: 0, based_input_seq: 0, summary: 'Original started fact is retained.' },
  { call_id: 'call_done', tool_name: 'native.read_file', tool_version: 1,
    status: 'succeeded', context_revision: 0, based_input_seq: 0 }];
  state.snapshot.next_tools_cursor = 'fixture_private_tool_cursor';
  codec.validateResponse('getRun', 200, state.snapshot);
  return state;
}
export function laterRecoveryPage(state) {
  const snapshot = structuredClone(state.snapshot);
  snapshot.tools = [{ ...snapshot.tools[0], call_id: 'call_later_page', summary: 'Call from the next bound page.' }];
  snapshot.next_tools_cursor = null;
  codec.validateResponse('getRun', 200, snapshot);
  return { runId: snapshot.run.id, version: snapshot.run.version, sequence: snapshot.run.last_event_seq,
    page: 1, hasMore: false, collection: 'tools', items: snapshot.tools };
}
