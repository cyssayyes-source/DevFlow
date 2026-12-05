import { codec, questionState } from './human-interaction-fixtures.mjs';

export function runActionState(status = 'running', pause = 'active') {
  const value = questionState();
  value.snapshot.question = null;
  Object.assign(value.snapshot.run, { status, pause_status: pause, blocking_question_id: null,
    finished_at: ['failed', 'cancelled', 'succeeded'].includes(status) ? '2026-12-06T00:00:00Z' : null });
  if (['failed', 'cancelled', 'succeeded'].includes(status)) {
    value.connection = 'idle';
    value.snapshot.run.result_message_id = 'message_formal_result';
    value.snapshot.messages.next_cursor = 'fixture_result_not_loaded';
  }
  codec.validateResponse('getRun', 200, value.snapshot);
  return value;
}
