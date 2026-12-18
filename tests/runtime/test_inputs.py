"""Business input/question races, immutable provenance, expiry and pause."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import hashlib
import sqlite3
import threading
import unittest
from unittest.mock import patch

from contracts.validation import ContractError
from devflow.conversations.messages import MessageSourceUnavailable
from devflow.runtime.inputs import InputService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.graph import DrainEvidence, GraphPosition, TaskPosition, WaitEvidence, WaitPosition
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.scheduler import _stamp
from tests.runtime.test_human import HumanFixture


class InputFixture(HumanFixture):
    def setup_inputs(self):
        self.setup_human()
        self.inputs = InputService(self.scheduler, self.store, self.human)

    def question(self, **changes):
        arguments = dict(request_id='ask', question_key='target', prompt='Choose the target',
            response_schema={'type': 'object', 'additionalProperties': False, 'required': ['target'],
                             'properties': {'target': {'type': 'string', 'title': 'Target', 'maxLength': 40, 'minLength': 1}}},
            allow_skip=True, based_input_seq=0, context_revision=0)
        arguments.update(changes)
        return self.human.stage_question(self.identity, **arguments)

    def command(self, binding, **changes):
        question = self.human.get(self.identity, binding)
        result = {'question_revision': binding.revision, 'expected_question_version': question['version'],
                  'disposition': 'submitted', 'values': {'target': 'actual target'}}
        result.update(changes)
        return result


class InputTests(InputFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_inputs()

    async def pending(self, **changes):
        request = self.question(**changes)
        binding = await self.human.prepare_wait(self.identity, request)
        origin = GraphPosition(self.identity, 'root', ('human',), (TaskPosition('task', 'human', '', 'root'),), (), 'boundary')
        reservation = self.scheduler.reserve(self.identity, segment_id='origin', operation='start', request={})
        self.scheduler.settle(reservation, origin, DrainEvidence(self.identity, True, True, 0, 0, origin.checkpoint_id))
        entry = await self.human.recheck_wait_entry(self.identity, request, binding, origin)
        target = WaitPosition(binding, 'interrupt', 'waiting', '', 'task')
        waiting = GraphPosition(self.identity, 'waiting', ('human',), (TaskPosition('task', 'human', '', 'waiting'),), (target,), 'human_wait')
        from devflow.agent.graph_documents import encode_graph_document
        from contracts.validation import loads
        reservation = self.scheduler.reserve(self.identity, segment_id='entered', operation='advance',
            request={'expected': loads(encode_graph_document(origin))})
        self.scheduler.settle(reservation, waiting, DrainEvidence(self.identity, True, True, 0, 0, waiting.checkpoint_id))
        self.human.confirm_wait(self.identity, binding, WaitEvidence(binding, 'entered', waiting, target), 'entered')
        return request, binding, entry, waiting

    async def test_guidance_receipt_message_origin_and_concurrent_sequence(self):
        gate = threading.Barrier(2)
        def receive(index):
            gate.wait(timeout=5)
            return self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': f'Input {index}'}, idempotency_key=f'key{index}')
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(receive, (1, 2)))
        self.assertEqual(sorted(item['input']['input_seq'] for item in results), [1, 2])
        first = results[0]
        self.assertEqual(self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'Input 1'}, idempotency_key='key1'), first)
        with self.assertRaises(IdempotencyConflict):
            self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'changed'}, idempotency_key='key1')
        with self.db.snapshot() as connection:
            rows = connection.execute('SELECT i.*,m.source_input_entry_id,m.content FROM run_input_entries i JOIN messages m ON m.id=i.message_id ORDER BY i.input_seq').fetchall()
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertEqual(row['source_input_entry_id'], row['id'])
                self.assertEqual(row['content'], row['message_text'])
                self.assertEqual(hashlib.sha256(row['content'].encode()).hexdigest(), row['message_hash'])
            self.assertEqual(connection.execute('SELECT count(*) FROM run_inputs').fetchone()[0], 1)
        page = self.inputs.list(self.identity.run_id, limit=1)
        self.assertEqual(page['next_after_input_seq'], 1)
        self.assertEqual((page['received_input_seq'], page['applied_input_seq']), (2, 0))

    async def test_guidance_is_atomic_on_message_failure_and_backlog_is_bounded(self):
        with patch.object(self.inputs.messages, 'create', side_effect=RuntimeError('message storage')):
            with self.assertRaises(RuntimeError):
                self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'no commit'}, idempotency_key='bad')
        self.assertEqual(self.inputs.list(self.identity.run_id)['items'], [])
        limited = InputService(self.scheduler, self.store, max_pending=1)
        limited.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'first'}, idempotency_key='first')
        with self.assertRaisesRegex(AdmissionDenied, 'INPUT_BACKLOG_FULL'):
            limited.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'second'}, idempotency_key='second')
        self.assertEqual(self.service.get(self.identity.run_id)['received_input_seq'], 1)

    async def test_queued_guidance_does_not_claim_workspace_or_clear_pause(self):
        # The fixture Run already holds this Workspace. A new Session may queue.
        queued = self.new_run(session='second')
        self.scheduler.set_pause(PauseCommand(queued['id'], 0, 'queued-pause', 'pause'))
        result = self.inputs.guidance(queued['id'], {'kind': 'guidance', 'text': 'queued input'}, idempotency_key='queued')
        self.assertEqual(result['run']['status'], 'queued')
        self.assertEqual(result['run']['pause_status'], 'paused')
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute('SELECT * FROM workspace_claims WHERE run_id=?', (queued['id'],)).fetchone())

    async def test_public_input_commands_gate_fresh_writes_only(self):
        _, binding, _, _ = await self.pending()
        request = self.command(binding)

        def deny(tx):
            raise AdmissionDenied("CONTROL_DENIED")

        def answer(admit):
            return self.human.answer(self.identity, binding, request, idempotency_key="a", admit=admit)

        def guidance(admit):
            return self.inputs.guidance(self.identity.run_id, {"kind": "guidance", "text": "test"},
                                        idempotency_key="g", admit=admit)

        for command in (answer, guidance):
            with self.assertRaisesRegex(AdmissionDenied, "CONTROL_DENIED"):
                command(deny)
            receipt = command(None)
            self.assertEqual(command(deny), receipt)

    async def test_answer_preserves_pause_and_guidance_preserves_answer_intent(self):
        _, binding, _, waiting = await self.pending()
        self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, 'pause', 'pause'))
        command = self.command(binding)
        answer = self.human.answer(self.identity, binding, command, idempotency_key='answer')
        original = self.human.pending_intent(self.identity, binding)
        self.assertEqual(self.human.answer(self.identity, binding, command, idempotency_key='answer'), answer)
        guidance = self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'reconsider'}, idempotency_key='guidance')
        self.assertEqual((answer['input']['input_seq'], guidance['input']['input_seq']), (1, 2))
        self.assertEqual(self.human.get(self.identity, binding)['status'], 'answered')
        self.assertEqual(self.human.pending_intent(self.identity, binding), original)
        self.assertEqual(self.service.get(self.identity.run_id)['pause_status'], 'requested')
        with self.assertRaisesRegex(AdmissionDenied, 'RUN_PAUSED'):
            self.reserve_resume_segment(waiting, original, 'resume')

    async def test_answer_receipt_survives_ownership_changes_and_terminal_claim_release(self):
        _, binding, _, _ = await self.pending()
        request = self.command(binding)
        response = self.human.answer(self.identity, binding, request, idempotency_key='answer')
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='recovering',execution_epoch=execution_epoch+1,worker_id='replacement' WHERE id=?",
                       (self.identity.run_id,))
            tx.commit()
        self.assertEqual(self.human.answer(self.identity, binding, request, idempotency_key='answer'), response)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='cancelled',finished_at=? WHERE id=?",
                       (_stamp(self.scheduler.clock()), self.identity.run_id))
            tx.execute('DELETE FROM workspace_claims WHERE run_id=?', (self.identity.run_id,))
            tx.commit()
        self.health.storage_fault('TEST_STORAGE_FAULT')
        self.assertEqual(self.human.answer(self.identity, binding, request, idempotency_key='answer'), response)
        with self.assertRaises(IdempotencyConflict):
            self.human.answer(self.identity, binding, {**request, 'values': {'target': 'changed'}}, idempotency_key='answer')
        for identity, target in ((replace(self.identity, run_id='another'), binding),
                                 (replace(self.identity, graph_thread_id='another'), binding),
                                 (self.identity, replace(binding, kind='approval')),
                                 (self.identity, replace(binding, revision=binding.revision + 1))):
            with self.subTest(identity=identity, binding=target), self.assertRaisesRegex(AdmissionDenied, 'WAIT_BINDING_CONFLICT'):
                self.human.answer(identity, target, request, idempotency_key='answer')
        with self.assertRaises(AdmissionDenied):
            self.human.answer(self.identity, binding, request, idempotency_key='new')
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM run_input_entries').fetchone()[0], 1)
            self.assertEqual(connection.execute('SELECT count(*) FROM question_resume_intents').fetchone()[0], 1)

    async def test_guidance_before_answer_withdraws_question_and_rejects_late_answer(self):
        _, binding, _, _ = await self.pending()
        command = self.command(binding)
        self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'new basis'}, idempotency_key='guidance')
        self.assertEqual(self.human.get(self.identity, binding)['status'], 'withdrawn')
        self.assertEqual(self.human.pending_intent(self.identity, binding).kind, 'withdraw')
        with self.assertRaisesRegex(AdmissionDenied, 'QUESTION_NOT_PENDING'):
            self.human.answer(self.identity, binding, command, idempotency_key='late')
        self.assertEqual(len(self.inputs.list(self.identity.run_id)['items']), 1)

    async def test_answer_at_expiry_commits_only_expiry_and_original_withdraw_intent(self):
        deadline = self.scheduler.clock() + timedelta(seconds=5)
        _, binding, _, _ = await self.pending(expires_at=_stamp(deadline), expiry_action='replan')
        command = self.command(binding)
        self.scheduler.clock = lambda: deadline
        with self.assertRaisesRegex(AdmissionDenied, 'QUESTION_EXPIRED'):
            self.human.answer(self.identity, binding, command, idempotency_key='expired')
        self.assertEqual(self.human.get(self.identity, binding)['status'], 'expired')
        intent = self.human.pending_intent(self.identity, binding)
        self.human.reconcile_control(self.identity, binding)
        self.assertEqual(self.human.pending_intent(self.identity, binding), intent)
        self.assertEqual(self.inputs.list(self.identity.run_id)['items'], [])
        with self.assertRaisesRegex(AdmissionDenied, 'QUESTION_EXPIRED'):
            self.human.answer(self.identity, binding, command, idempotency_key='expired')

    async def test_concurrent_answers_accept_once_and_later_expiry_preserves_history(self):
        deadline = self.scheduler.clock() + timedelta(seconds=5)
        _, binding, _, _ = await self.pending(expires_at=_stamp(deadline), expiry_action='replan')
        command = self.command(binding)
        gate = threading.Barrier(2)
        def answer(index):
            gate.wait(timeout=5)
            try:
                return self.human.answer(self.identity, binding, {**command, 'values': {'target': str(index)}}, idempotency_key=f'answer{index}')
            except AdmissionDenied as error:
                return error.code
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(answer, (1, 2)))
        self.assertEqual(sum(isinstance(result, dict) for result in results), 1)
        intent = self.human.pending_intent(self.identity, binding)
        self.scheduler.clock = lambda: deadline
        self.human.reconcile_control(self.identity, binding)
        self.assertEqual(self.human.get(self.identity, binding)['status'], 'answered')
        self.assertEqual(self.human.pending_intent(self.identity, binding), intent)
        self.assertEqual(len(self.inputs.list(self.identity.run_id)['items']), 1)

    async def test_allowed_skip_creates_one_structured_input_and_rejects_integer_float_version(self):
        _, binding, _, _ = await self.pending()
        command = self.command(binding)
        with self.assertRaises(ValueError):
            self.human.answer(self.identity, binding, {**command, 'question_revision': float(binding.revision)}, idempotency_key='float')
        command.pop('values')
        command['disposition'] = 'skipped'
        response = self.human.answer(self.identity, binding, command, idempotency_key='skip')
        self.assertEqual(response['input']['disposition'], 'skipped')
        self.assertNotIn('values', response['input'])
        self.assertEqual(self.human.get(self.identity, binding)['status'], 'skipped')

    async def test_fail_run_expiry_preserves_wait_and_durable_stop_reason(self):
        deadline = self.scheduler.clock() + timedelta(seconds=5)
        _, binding, _, _ = await self.pending(expires_at=_stamp(deadline), expiry_action='fail_run')
        self.scheduler.clock = lambda: deadline
        self.human.reconcile_control(self.identity, binding)
        run = self.service.get(self.identity.run_id)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT stop_reason FROM runs WHERE id=?', (self.identity.run_id,)).fetchone()[0], 'QUESTION_EXPIRED')
        self.assertEqual(run['blocking_question_id'], binding.wait_id)
        self.assertEqual(run['status'], 'waiting_input')
        with self.assertRaisesRegex(AdmissionDenied, 'WAIT_INTENT_UNAVAILABLE'):
            self.human.pending_intent(self.identity, binding)

    async def test_skip_requires_permission_and_is_explicit_input(self):
        _, binding, _, _ = await self.pending(allow_skip=False)
        request = self.command(binding, disposition='skipped')
        request.pop('values')
        with self.assertRaisesRegex(ContractError, 'QUESTION_SKIP_NOT_ALLOWED'):
            self.human.answer(self.identity, binding, request, idempotency_key='skip')
        self.assertEqual(self.inputs.list(self.identity.run_id)['items'], [])

    async def test_preparing_question_occupies_same_slot_and_expiry_never_publishes(self):
        deadline = self.scheduler.clock() + timedelta(seconds=1)
        request = self.question(expires_at=_stamp(deadline), expiry_action='replan')
        binding = await self.human.prepare_wait(self.identity, request)
        with self.assertRaisesRegex(AdmissionDenied, 'RUN_WAIT_SLOT_OCCUPIED'):
            await self.human.prepare_wait(self.identity, self.request)
        self.scheduler.clock = lambda: deadline
        self.human.reconcile_control(self.identity, binding)
        self.assertEqual(self.human.get(self.identity, binding)['status'], 'expired')
        self.assertEqual(self.service.get(self.identity.run_id)['blocking_question_id'], binding.wait_id)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM question_resume_intents').fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='question.requested'").fetchone()[0], 0)

    async def test_unanswerable_question_and_forged_provenance_are_rejected(self):
        with self.assertRaises(ContractError):
            self.question(response_schema={'type': 'object', 'additionalProperties': False, 'required': ['n'],
                'properties': {'n': {'type': 'integer', 'title': 'Number', 'minimum': 0.1, 'maximum': 0.9}}})
        entry = self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'real'}, idempotency_key='real')['input']
        with self.db.transaction() as tx:
            with self.assertRaises(sqlite3.IntegrityError):
                tx.execute('UPDATE run_input_entries SET payload=? WHERE id=?', ('{}', entry['id']))
            with self.assertRaises(StorageError):
                tx.commit()
        original = self.inputs.messages.get(entry['message_id'], session_id=self.service.get(self.identity.run_id)['session_id'])
        forged = {**original, 'id': 'forged-message', 'source_input_entry_id': 'invented-input'}
        with self.db.transaction() as tx:
            with self.assertRaises(MessageSourceUnavailable):
                self.inputs.messages.create(tx, forged)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertIsNone(self.inputs.messages.get('forged-message', session_id=original['session_id']))

    async def test_recovery_guidance_stays_recovering_and_answer_is_rejected(self):
        _, binding, _, _ = await self.pending()
        command = self.command(binding)
        with self.db.transaction() as tx:
            tx.execute("UPDATE runs SET status='recovering' WHERE id=?", (self.identity.run_id,))
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, 'QUESTION_NOT_PENDING'):
            self.human.answer(self.identity, binding, command, idempotency_key='recovery-answer')
        response = self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'recovery input'}, idempotency_key='recovery-input')
        self.assertEqual(response['run']['status'], 'recovering')
