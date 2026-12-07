import assert from 'node:assert/strict';
import test from 'node:test';
import { readSourceSelections, selectedMessage, selectableMessage, updateSourceSelection } from '../src/renderer/features/workbench/sourceSelection.ts';
import { runActionState } from './run-actions-fixtures.mjs';

const original = () => {
  const state = runActionState('succeeded');
  const message = { id: state.snapshot.run.result_message_id, run_id: state.snapshot.run.id, version: 1,
    role: 'assistant', status: 'final', usage_class: 'run_result', source_input_entry_id: null,
    source_model_step_id: 'step_one', source_attempt_id: 'attempt_one', content: 'Original result' };
  return { state, message };
};

test('only original final formal result and final user request are offered as historical sources', () => {
  const { state, message } = original();
  assert.equal(selectableMessage(message, state), true);
  for (const change of [{ status: 'partial' }, { status: 'draft' }, { usage_class: 'superseded' }, { usage_class: 'process' },
    { id: 'different_result' }, { run_id: 'other_run' }, { source_input_entry_id: 'input_one' }])
    assert.equal(selectableMessage({ ...message, ...change }, state), false);
  const user = { ...message, role: 'user', usage_class: 'process', source_model_step_id: null, source_attempt_id: null };
  assert.equal(selectableMessage(user, state), true);
  assert.equal(selectableMessage({ ...user, source_input_entry_id: 'guidance' }, state), false);
  assert.equal(selectableMessage({ ...user, source_model_step_id: 'step' }, state), false);
});

test('stale, foreign or nonterminal Run state does not authorize a result selection', () => {
  const { state, message } = original();
  assert.equal(selectableMessage(message, null), false);
  assert.equal(selectableMessage(message, { ...state, stale: true }), false);
  for (const field of ['runId', 'sessionId', 'workspaceId'])
    assert.equal(selectableMessage(message, { ...state, selection: { ...state.selection, [field]: 'other' } }), false);
  assert.equal(selectableMessage(message, { ...state, snapshot: { ...state.snapshot, run: { ...state.snapshot.run, status: 'running' } } }), false);
});

test('source previews preserve code points, remain bounded and do not persist full message content', () => {
  const { message } = original();
  const selected = selectedMessage({ ...message, content: '  \n' + '\u{1f600}'.repeat(161) });
  assert.equal([...selected.preview].length, 160); assert.equal(selected.preview, '\u{1f600}'.repeat(160));
  assert.deepEqual(Object.keys(selected).sort(), ['id', 'preview', 'role', 'runId', 'version']);
  assert.equal(selectedMessage({ ...message, content: undefined }).preview, '');
});

test('session source storage keeps explicit order through reload, removal and unrelated conversations', () => {
  const source = selectedMessage(original().message);
  let entries = updateSourceSelection([], 'session_one', [source, { ...source, id: 'second' }]);
  entries = updateSourceSelection(entries, 'session_two', [{ ...source, id: 'other' }]);
  assert.deepEqual(readSourceSelections(JSON.stringify(entries)), entries);
  assert.deepEqual(entries[0].messages.map((item) => item.id), [source.id, 'second']);
  const updated = updateSourceSelection(entries, 'session_one', []);
  assert.deepEqual(updated, [entries[1]]); assert.equal(entries[0].messages.length, 2);
  assert.deepEqual(readSourceSelections(null), []);
});

test('malformed, duplicate, unbounded and injected source metadata fails without replacing existing storage', () => {
  const source = selectedMessage(original().message), valid = [{ sessionId: 'session_one', messages: [source] }];
  const invalid = [null, {}, [valid[0], valid[0]], [{ ...valid[0], extra: true }],
    [{ ...valid[0], messages: [source, source] }], [{ ...valid[0], sessionId: '../bad' }],
    ...[{ id: '' }, { version: 0 }, { version: 1.5 }, { preview: 'x'.repeat(161) }, { preview: '\0' },
      { role: 'system' }, { runId: '../run' }, { extra: true }].map((change) => [{ ...valid[0], messages: [{ ...source, ...change }] }]),
    [{ ...valid[0], messages: Array.from({ length: 101 }, (_, i) => ({ ...source, id: `message_${i}` })) }]];
  for (const value of invalid) assert.throws(() => readSourceSelections(JSON.stringify(value)));
  assert.throws(() => readSourceSelections('x'.repeat(1_000_001)));
  assert.deepEqual(valid, [{ sessionId: 'session_one', messages: [source] }]);
});
