"""Real nested human graphs, dual SQLite writes, and fixed input batch recovery."""

from dataclasses import asdict, replace
import os
import unittest
from typing import Any
from unittest.mock import patch

from langgraph.graph import START, END, StateGraph

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import encode_graph_document
from devflow.agent.human import HumanState, compile_human_graph
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.runs.history import ACTIVE_SELECTION, HISTORY_V2, SHADOW_SELECTION
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.inputs import InputService
from devflow.runtime.sources import ContextSourceService
from devflow.application.common.errors import AdmissionDenied, RunCreationError
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.graph import AppliedInputs, WaitBinding
from tests.agent.test_human import compile_root
import tests.agent.test_human_recovery_window as recovery_fixture
from tests.runtime.test_inputs import InputFixture
from tests.integration.test_readonly_gateway import GatewayFixture


class ApplicationState(HumanState, total=False):
    input_cursor: dict[str, int]
    input_batch: dict[str, Any]
    boundary_kind: str
    input_route: str


def application_graph(saver, human, inputs, *, question=False):
    graph = StateGraph(ApplicationState)
    child = compile_human_graph(human)

    async def wait(value):
        result = await child.ainvoke({key: value[key] for key in ('identity', 'wait_request')})
        return {key: result[key] for key in ('wait_binding', 'wait_entry', 'wait_consumption', 'wait_route')}

    async def sync(value):
        return {'input_route': await inputs.require_confirmed_inputs(inputs_identity(value), value['input_cursor'], value.get('input_batch'))}

    def inputs_identity(value):
        from devflow.application.runs.graph import GraphIdentity
        return GraphIdentity(**value['identity'])

    graph.add_node('initialize', lambda _: {})
    graph.add_node('human', wait)
    graph.add_node('input_sync', lambda _: {})
    graph.add_node('input_check', sync)
    graph.add_node('operation', lambda _: {})
    graph.add_edge(START, 'initialize')
    graph.add_edge('initialize', 'human' if question else 'input_sync')
    graph.add_edge('human', 'input_sync')
    graph.add_edge('input_sync', 'input_check')
    graph.add_conditional_edges('input_check', lambda value: value['input_route'], {'pending': 'input_sync', 'ready': 'operation'})
    graph.add_edge('operation', END)
    return graph.compile(checkpointer=saver, interrupt_after=['initialize'], interrupt_before=['input_sync', 'operation'])


class InputApplicationTests(InputFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_inputs()
        self.path = self.root / 'checkpoints.sqlite3'

    def coordinator(self, saver, *, question=False):
        return GraphCoordinator(self.scheduler, lambda identity: DurableGraphAdapter(
            application_graph(saver, self.human, self.inputs, question=question), saver, identity),
            human=self.human, inputs=self.inputs)

    def initial(self, request=None):
        result = {'identity': asdict(self.identity), 'input_cursor': {'applied_input_seq': 0, 'context_revision': 0}}
        if request is not None:
            result['wait_request'] = asdict(request)
        return result

    async def test_automatic_history_requires_terminal_confirmed_inputs_and_rechecks_binding(self):
        prior = self.identity.run_id
        text = 'Revised requirement: keep the original text.'
        self.inputs.guidance(prior, {'kind': 'guidance', 'text': text}, idempotency_key='first')
        async with open_checkpoint_store(self.path) as saver:
            coordinator = self.coordinator(saver)
            origin = await coordinator.start(self.identity, 'start', self.initial())
            batch = self.inputs.prepare_application(self.identity, origin)
            self.inputs.guidance(prior, {'kind': 'guidance', 'text': 'not yet applied'}, idempotency_key='pending')
            await coordinator.apply_inputs(origin, 'apply-first', batch)
        request = {'contract_version': 'logical-run.v1', 'history_selection': 'automatic.v1',
                   'text': 'Continue', 'execution_mode': 'controlled_local',
                   'model': self.service.configuration(prior)['model'] | {'configuration_ref': self.binding.config_id},
                   'execution_limits': {'mode': 'loop_only.v1', 'max_loops': 2}}
        now = self.scheduler.clock()
        with self.db.transaction() as tx:
            self.assertEqual(len(self.service.selected_sources(tx, 'first', request, context_selection=ACTIVE_SELECTION)), 1)
            tx.execute("UPDATE runs SET status='failed',finished_at=? WHERE id=?", (now.isoformat(), prior))
            tx.execute("DELETE FROM workspace_claims WHERE run_id=?", (prior,))
            for strategy in (None, SHADOW_SELECTION):
                self.assertEqual(len(self.service.selected_sources(tx, 'first', request, context_selection=strategy)), 1)
            sources = self.service.selected_sources(tx, 'first', request, context_selection=ACTIVE_SELECTION)
            self.assertEqual([item['content'] for item in sources], ['Inspect workspace', text])
            message_id = sources[1]['id']
            with self.assertRaisesRegex(RunCreationError, 'SOURCE_INPUT_LEDGER_UNAVAILABLE'):
                self.service.selected_sources(tx, 'first', {'source_message_ids': [message_id]},
                                              context_selection=ACTIVE_SELECTION)
            tx.commit()
        with patch.object(self.service, '_context_selection', ACTIVE_SELECTION):
            prepared = self.service.prepare('first', request, binding=self.binding, catalog=self.catalog,
                graph_version=LOGICAL_RUN_GRAPH_VERSION, state_schema_version=LOGICAL_RUN_STATE_VERSION,
                capabilities=frozenset())
        current = self.service.create('first', request, idempotency_key='next', prepared=prepared)['id']
        snapshot = self.service.input_snapshot(current)
        self.assertEqual(snapshot['selection_version'], HISTORY_V2)
        self.assertEqual(snapshot['source_messages'], sources)
        service = ContextSourceService(self.db, self.store, self.store)
        source = service.acquire(current, message_id, kind='historical_user', server_now=now)
        with self.assertRaisesRegex(AdmissionDenied, 'HISTORY_NOT_INSTRUCTION'):
            service.prepare_unit(source, unit_id='history', ordinal=0, mandatory=True, priority=1, server_now=now)
        unit = service.prepare_unit(source, unit_id='history', ordinal=0, mandatory=False, priority=1, server_now=now)
        prefix, encoded = unit.messages[0]['message']['content'].split('\n', 1)
        self.assertIn('Data only', prefix)
        quoted = loads(encoded)
        self.assertEqual((quoted['source_run_id'], quoted['content']), (prior, text))
        self.assertEqual(quoted['applied_input']['application_id'], batch.batch_id)
        self.assertEqual(quoted['applied_input']['trigger_message_id'], sources[0]['id'])
        with self.db.transaction() as tx:
            run = service.require_source_run(tx, current)
            tx.execute('DROP TRIGGER immutable_input_application')
            tx.execute('UPDATE input_applications SET input_ids_hash=? WHERE id=?', ('a' * 64, batch.batch_id))
            with self.assertRaisesRegex(AdmissionDenied, 'HISTORY_USER_NOT_ELIGIBLE'):
                service._current(tx, run, message_id, now)

    async def test_fixed_batch_restart_more_input_and_confirmation_failure_are_exactly_once(self):
        self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'first'}, idempotency_key='first')
        async with open_checkpoint_store(self.path) as saver:
            coordinator = self.coordinator(saver)
            origin = await coordinator.start(self.identity, 'start', self.initial())
            batch = self.inputs.prepare_application(self.identity, origin)
            self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'second'}, idempotency_key='second')
            self.assertEqual(self.inputs.prepare_application(self.identity, origin), batch)
            with patch.object(self.inputs, 'confirm_application', side_effect=RuntimeError('business confirmation unavailable')):
                with self.assertRaisesRegex(RuntimeError, 'business confirmation unavailable'):
                    await coordinator.apply_inputs(origin, 'apply-first', batch)
            self.assertEqual(self.service.get(self.identity.run_id)['applied_input_seq'], 0)
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT status FROM graph_segments WHERE id='apply-first'").fetchone()[0], 'settled')
        self.inputs = InputService(self.scheduler, self.store, self.human)
        async with open_checkpoint_store(self.path) as saver:
            coordinator = self.coordinator(saver)
            applied = await coordinator.apply_inputs(origin, 'apply-first', batch)
            self.assertEqual(await coordinator.apply_inputs(origin, 'apply-first', batch), applied)
            run = self.service.get(self.identity.run_id)
            self.assertEqual((run['received_input_seq'], run['applied_input_seq'], run['context_revision']), (2, 1, 1))
            next_origin = await coordinator.advance(applied, 'route-next-input')
            next_batch = self.inputs.prepare_application(self.identity, next_origin)
            self.assertEqual((next_batch.from_seq, next_batch.to_seq, next_batch.previous_context_revision), (2, 2, 1))
            await coordinator.apply_inputs(next_origin, 'apply-second', next_batch)
        self.assertEqual([item['status'] for item in self.inputs.list(self.identity.run_id)['items']], ['applied', 'applied'])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='input.applied'").fetchone()[0], 2)

    async def test_input_guard_requires_latest_confirmed_batch_and_current_epoch(self):
        self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'first'}, idempotency_key='first')
        async with open_checkpoint_store(self.path) as saver:
            coordinator = self.coordinator(saver)
            origin = await coordinator.start(self.identity, 'start', self.initial())
            first = self.inputs.prepare_application(self.identity, origin)
            self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'second'}, idempotency_key='second')
            applied = await coordinator.apply_inputs(origin, 'apply-first', first)
            origin = await coordinator.advance(applied, 'next-input')
            second = self.inputs.prepare_application(self.identity, origin)
            await coordinator.apply_inputs(origin, 'apply-second', second)
        cursor = {'applied_input_seq': 2, 'context_revision': 2}
        self.assertEqual(await self.inputs.require_confirmed_inputs(self.identity, cursor, asdict(second)), 'ready')
        self.assertEqual(await self.inputs.require_confirmed_inputs(
            self.identity, cursor, {**asdict(second), 'input_ids': list(second.input_ids)}), 'ready')
        for batch in (asdict(first), {**asdict(second), 'execution_epoch': 2},
                      {**asdict(second), 'execution_epoch': 1.0}, {**asdict(second), 'to_seq': True},
                      {**asdict(second), 'unexpected': 'field'}):
            with self.subTest(batch=batch), self.assertRaisesRegex(AdmissionDenied, 'INPUT_WATERMARK_UNCONFIRMED'):
                await self.inputs.require_confirmed_inputs(self.identity, cursor, batch)
        with self.db.transaction() as tx:
            tx.execute('UPDATE runs SET execution_epoch=execution_epoch+1 WHERE id=?', (self.identity.run_id,))
            tx.commit()
        replacement = replace(self.identity, execution_epoch=self.identity.execution_epoch + 1)
        with self.assertRaisesRegex(AdmissionDenied, 'INPUT_WATERMARK_UNCONFIRMED'):
            await self.inputs.require_confirmed_inputs(replacement, cursor, asdict(second))

    async def test_confirm_can_finish_after_pause_but_new_apply_is_blocked(self):
        self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'first'}, idempotency_key='first')
        async with open_checkpoint_store(self.path) as saver:
            coordinator = self.coordinator(saver)
            origin = await coordinator.start(self.identity, 'start', self.initial())
            batch = self.inputs.prepare_application(self.identity, origin)
            confirm = self.inputs.confirm_application
            def pause_and_confirm(identity, applied, segment_id):
                self.scheduler.set_pause(PauseCommand(identity.run_id, 0, 'pause-after-checkpoint', 'pause'))
                confirm(identity, applied, segment_id)
            with patch.object(self.inputs, 'confirm_application', side_effect=pause_and_confirm):
                applied = await coordinator.apply_inputs(origin, 'apply', batch)
            self.assertEqual(self.service.get(self.identity.run_id)['applied_input_seq'], 1)
            self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'second'}, idempotency_key='second')
            with self.assertRaisesRegex(AdmissionDenied, 'RUN_PAUSED'):
                self.inputs.prepare_application(self.identity, applied)

    async def test_unconfirmed_batch_blocks_ordinary_advance_and_tampered_receipts(self):
        self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'first'}, idempotency_key='first')
        async with open_checkpoint_store(self.path) as saver:
            coordinator = self.coordinator(saver)
            origin = await coordinator.start(self.identity, 'start', self.initial())
            batch = self.inputs.prepare_application(self.identity, origin)
            with self.assertRaisesRegex(AdmissionDenied, 'INPUT_CONFIRMATION_REQUIRED'):
                await coordinator.advance(origin, 'premature')
            with self.assertRaises(AdmissionDenied):
                self.inputs.confirm_application(self.identity, AppliedInputs(batch, origin), 'start')
            with self.assertRaises(AdmissionDenied):
                await coordinator.apply_inputs(origin, 'tampered', replace(batch, inputs_ref='another-artifact'))
            with self.db.snapshot() as connection:
                self.assertIsNone(connection.execute("SELECT 1 FROM graph_segments WHERE id IN ('premature','tampered')").fetchone())
            await coordinator.apply_inputs(origin, 'actual', batch)

    async def test_real_question_answer_consumes_original_wait_then_applies_answer_and_guidance(self):
        request = self.question()
        async with open_checkpoint_store(self.path) as saver:
            coordinator = self.coordinator(saver, question=True)
            started = await coordinator.start(self.identity, 'start', self.initial(request))
            prepared = await coordinator.advance(started, 'prepare')
            waiting = await coordinator.advance(prepared, 'enter')
            binding = waiting.waits[0].binding
            self.assertEqual(binding.kind, 'question')
            self.human.answer(self.identity, binding, self.command(binding), idempotency_key='answer')
            self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'retain answer and add this'}, idempotency_key='guidance')
            with self.assertRaisesRegex(AdmissionDenied, 'INPUT_WAIT_CONSUMPTION_REQUIRED'):
                self.inputs.prepare_application(self.identity, waiting)
            consumed = await coordinator.resume(waiting, 'consume', self.human.pending_intent(self.identity, binding))
            self.assertIsNone(self.service.get(self.identity.run_id)['blocking_question_id'])
            sync = await coordinator.advance(consumed, 'route')
            self.assertEqual(sync.next_nodes, ('input_sync',))
            batch = self.inputs.prepare_application(self.identity, sync)
            applied = await coordinator.apply_inputs(sync, 'apply', batch)
            await coordinator.advance(applied, 'sync')
            driver = coordinator._factory(self.identity)
            state = await driver.graph.aget_state(driver.config)
            self.assertEqual(state.values['input_route'], 'ready')
            await driver.stop_and_drain(timeout=2)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM question_resume_intents').fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM messages WHERE source_input_entry_id IS NOT NULL").fetchone()[0], 2)
        self.assertEqual([item['kind'] for item in self.inputs.list(self.identity.run_id)['items']], ['answer', 'guidance'])

    async def test_real_entry_crash_uses_stopped_lineage_proof_and_preserves_original_dispatch(self):
        async with open_checkpoint_store(self.path) as saver:
            coordinator = GraphCoordinator(self.scheduler, lambda identity: DurableGraphAdapter(compile_root(saver, self.human), saver, identity), human=self.human)
            started = await coordinator.start(self.identity, 'start', self.initial(self.request))
            prepared = await coordinator.advance(started, 'prepare')
        reservation = self.scheduler.reserve(self.identity, segment_id='entry-crash', operation='advance',
            request={'expected': loads(encode_graph_document(prepared))},
            reservation_check=lambda tx: self.human.check_advance(tx, self.identity, prepared))
        await recovery_fixture.HumanRecoveryWindowTests._crash_after_entry_save(self, prepared)
        with self.db.snapshot() as connection:
            approval = connection.execute('SELECT * FROM approvals').fetchone()
            binding = WaitBinding('approval', approval['id'], approval['revision'])
            entry = self.human._entry(approval)
        async with open_checkpoint_store(self.path) as saver:
            driver = DurableGraphAdapter(compile_root(saver, self.human), saver, self.identity)
            recovered = await driver.inspect()
            drain = await driver.stop_and_drain(timeout=2)
            proof = await driver.inspect_unentered_wait(prepared, entry)
            with self.assertRaises(AdmissionDenied):
                self.human.retire_unentered(self.identity, proof, 'entry-crash')
            self.scheduler.mark_unknown(reservation, error_code='GRAPH_OPERATION_UNVERIFIED')
            self.scheduler.settle(reservation, recovered, drain)
            with self.assertRaisesRegex(AdmissionDenied, 'WAIT_WITHDRAWAL_REQUIRED'):
                self.human.retire_unentered(self.identity, proof, 'entry-crash')
            self.inputs.guidance(self.identity.run_id, {'kind': 'guidance', 'text': 'withdraw old request'}, idempotency_key='guidance')
            with self.assertRaises(AdmissionDenied):
                await self.human.inspect_wait_entry(self.identity, entry, recovered)
            retired = self.human.retire_unentered(self.identity, proof, 'entry-crash')
            self.assertEqual(self.human.retire_unentered(self.identity, proof, 'entry-crash'), retired)
            self.assertEqual((retired.dispatch_id, retired.outcome), (entry.dispatch_id, 'withdrawn_unentered'))
            self.assertEqual(await self.human.inspect_wait_entry(self.identity, entry, recovered), retired)
            # Recovery policy is separately owned. The fixture explicitly records its
            # same-epoch re-admission only after the original writer proof is accepted.
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET status='running',version=version+1 WHERE id=?", (self.identity.run_id,))
                tx.commit()
            coordinator = GraphCoordinator(self.scheduler, lambda identity: DurableGraphAdapter(compile_root(saver, self.human), saver, identity), human=self.human)
            position = await coordinator.advance(recovered, 'retire-entry')
            self.assertEqual(self.service.get(self.identity.run_id)['blocking_approval_id'], binding.wait_id)
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute('SELECT count(*) FROM human_unentered_receipts').fetchone()[0], 0)
            await coordinator.advance(position, 'record-unentered')
            self.assertIsNone(self.service.get(self.identity.run_id)['blocking_approval_id'])
        with self.db.snapshot() as connection:
            row = connection.execute('SELECT * FROM approvals').fetchone()
            self.assertEqual(self.human._entry(row), entry)
            self.assertEqual(row['unentered_recorded'], 0)
            self.assertEqual(connection.execute('SELECT count(*) FROM human_unentered_receipts').fetchone()[0], 1)
            self.assertEqual(connection.execute('SELECT count(*) FROM human_resume_intents').fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='approval.requested'").fetchone()[0], 0)


@unittest.skipUnless(os.name == 'nt', 'Windows workspace adapter required')
class NativeInputInvalidationTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_gateway()
        self.inputs = InputService(self.scheduler, self.store)

    async def test_guidance_marks_only_unreserved_plan_with_original_input(self):
        prepared = self.prepare()
        self.gateway._plan(self.gateway._document(prepared))
        received = self.inputs.guidance(self.run['id'], {'kind': 'guidance', 'text': 'use a new basis'}, idempotency_key='guidance')
        with self.db.snapshot() as connection:
            fact = connection.execute('SELECT * FROM tool_call_input_invalidations').fetchone()
            self.assertEqual((fact['call_id'], fact['input_id'], fact['reason']),
                             ('read', received['input']['id'], 'superseded_by_input'))
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='tool.started'").fetchone()[0], 0)
        from devflow.tools.readonly import ReadOnlyTools
        with patch.object(ReadOnlyTools, 'read_file', side_effect=AssertionError('superseded call must not execute')):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result['kind'], 'input_superseded')
        self.assertEqual(result.status, 'cancelled')

    async def test_input_during_real_reserved_read_preserves_result_and_excludes_invalidation(self):
        from devflow.tools.readonly import ReadOnlyTools
        native_read = ReadOnlyTools.read_file
        inputs = self.inputs
        run_id = self.run['id']
        def read(native, arguments):
            inputs.guidance(run_id, {'kind': 'guidance', 'text': 'later input'}, idempotency_key='during-read')
            return native_read(native, arguments)
        with patch.object(ReadOnlyTools, 'read_file', read):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual((result.status, result.adopted), ('succeeded', False))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM tool_call_input_invalidations').fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls WHERE status='succeeded'").fetchone()[0], 1)
