"""SDK mapped calls through real nested HITL, both SQLite stores and file writes.

The root and role criteria are explicit test composition; production call mapping,
approval consumption, reservation, result settlement and journal are exercised.
"""

from dataclasses import asdict
from copy import deepcopy
from datetime import timedelta
import os
import unittest
from unittest.mock import patch

import httpx
from langgraph.graph import START, StateGraph

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.model_call import compile_model_call_graph
from devflow.agent.tool_cycle import compile_tool_cycle_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.patches import PatchJournal
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelOutcome, ModelRoleRequest
from devflow.runtime.role_candidates import RoleCandidateContext
from tests.agent.test_workflows import WorkflowState
from tests.runtime.test_tool_cycle import ToolCycleFixture


@unittest.skipUnless(os.name == 'nt', 'Actual Windows workspace required')
class MappedPatchTests(ToolCycleFixture, unittest.IsolatedAsyncioTestCase):
    patch_tool = True

    async def setup_graph(self):
        f = self.fixture
        await f.prepare_request()
        f.prepared_step = f.register_step()
        f.role_context = RoleCandidateContext(f.basis, frozenset())
        self.roles = f.role_service()
        self.bind_cycle()
        self.sequence = 0
        self.saver = await self.enterAsyncContext(open_checkpoint_store(f.data / 'checkpoints.sqlite3'))
        self.coordinator = GraphCoordinator(f.scheduler, self.driver, human=self.human)
        initial = {'identity': asdict(f.identity), 'input_cursor': {'applied_input_seq': 0, 'context_revision': 0},
            'model_request': asdict(ModelRoleRequest(f.prepared_step.request_id, 'actor', 'mapped-patch-test'))}
        return await self.coordinator.start(f.identity, self.segment(), initial)

    def segment(self):
        self.sequence += 1
        return 'mapped_segment_' + str(self.sequence)

    def driver(self, identity):
        f = self.fixture
        model = compile_model_call_graph(f)
        tools = compile_tool_cycle_graph(self.cycle, max_calls=2)

        async def model_node(state):
            result = await model.ainvoke({key: state[key] for key in ('identity', 'model_request')})
            decision = await self.roles.load_role_decision(identity, ModelOutcome(**result['model_outcome']))
            return {'model_step': result['model_step'], 'model_outcome': result['model_outcome'], 'group_ref': decision.group_ref}

        async def tools_node(state):
            result = await tools.ainvoke({key: state[key] for key in ('identity', 'group_ref')})
            return {key: result[key] for key in ('tool_cycle_result', 'group_evidence_ref') if key in result}

        root = StateGraph(WorkflowState)
        root.add_node('initialize', lambda _: {})
        root.add_node('model', model_node)
        root.add_node('tools', tools_node)
        root.add_node('completion_boundary', lambda _: {'boundary_kind': 'completion_candidate', 'completion': 'fixture'})
        root.add_node('completion_gate', lambda _: {'boundary_kind': 'boundary'})
        root.add_node('input_sync', lambda _: {})
        for origin, target in ((START, 'initialize'), ('initialize', 'model'), ('model', 'tools'),
                ('tools', 'completion_boundary'), ('completion_boundary', 'completion_gate'),
                ('completion_gate', 'input_sync'), ('input_sync', 'model')):
            root.add_edge(origin, target)
        graph = root.compile(checkpointer=self.saver, interrupt_after=['initialize', 'completion_boundary'],
                             interrupt_before=['completion_gate', 'input_sync'])
        driver = DurableGraphAdapter(graph, self.saver, identity)
        f.driver = self.current_driver = driver
        self.addAsyncCleanup(f.stop_driver, driver)
        return driver

    async def waiting(self):
        with patch.object(WindowsWorkspace, 'write_file', side_effect=AssertionError('write before approval')):
            position = await self.setup_graph()
            for _ in range(12):
                if position.waits:
                    break
                position = await self.coordinator.advance(position, self.segment())
            else:
                self.fail('No real nested approval interrupt')
        values = (await self.current_driver.graph.aget_state(self.current_driver.config)).values
        self.group = await self.cycle.load_tool_group(self.fixture.identity, values['group_ref'])
        self.call_id = self.group.call_ids[0]
        return position

    async def decide(self, position, decision):
        f = self.fixture
        binding = position.waits[0].binding
        current = self.human.get(f.identity, binding)
        self.human.decide(f.identity, binding, {'decision': decision, 'approval_revision': binding.revision,
            'expected_approval_version': current['version'], 'expected_run_version': f.runs.get(f.run['id'])['version']},
            idempotency_key='mapped-decision')
        with patch.object(WindowsWorkspace, 'write_file', side_effect=AssertionError('write before receipt confirmation')):
            return await self.coordinator.resume(position, self.segment(), self.human.pending_intent(f.identity, binding))

    async def finish(self, position):
        for _ in range(12):
            if position.kind == 'completion_candidate':
                return (await self.current_driver.graph.aget_state(self.current_driver.config)).values
            position = await self.coordinator.advance(position, self.segment())
        self.fail('Mapped tool graph did not finish')

    async def test_real_approval_original_mapping_and_completed_reentry(self):
        position = await self.waiting()
        f = self.fixture
        position = await self.decide(position, 'approve')
        values = await self.finish(position)
        self.assertEqual(values['tool_cycle_result'], 'ready')
        self.assertEqual((f.repo / 'one.txt').read_bytes(), b'updated one.txt\n')
        self.assertEqual((f.repo / 'two.txt').read_bytes(), b'updated two.txt\n')
        with f.db.snapshot() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM role_tool_mappings').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM patch_authorizations').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT status,adopted FROM tool_calls').fetchone()[:], ('succeeded', 1))
        with patch.object(PatchJournal, 'prepare', side_effect=AssertionError('changed targets cannot reprepare')):
            known = await self.cycle.inspect_tool_call(f.identity, self.group, self.call_id)
            self.assertEqual(known.kind, 'known')
            self.assertEqual((await self.cycle.execute_tool_once(f.identity, self.group, known)).kind, 'known')
        self.assertEqual(len(f.http_calls), 1)

    async def test_real_denial_keeps_not_executed_fact_and_full_result_projection(self):
        position = await self.waiting()
        f = self.fixture
        with patch.object(WindowsWorkspace, 'write_file', side_effect=AssertionError('denied call cannot write')):
            position = await self.decide(position, 'deny')
            values = await self.finish(position)
        self.assertEqual(values['tool_cycle_result'], 'ready')
        self.assertEqual((f.repo / 'one.txt').read_bytes(), b'original\n')
        with f.db.snapshot() as db:
            row = db.execute('SELECT status,result,result_projection_id FROM tool_calls').fetchone()
            self.assertEqual(row['status'], 'denied')
            self.assertEqual(loads(row['result'])['kind'], 'not_started')
            self.assertIsNotNone(row['result_projection_id'])
            self.assertEqual(db.execute('SELECT count(*) FROM patch_authorizations').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT reason FROM tool_group_closures').fetchone()[0], 'denied')
            self.assertEqual(set(r[0] for r in db.execute('SELECT status FROM file_changes')), {'not_applied'})

    async def test_expired_first_approval_closes_entire_original_unreserved_group(self):
        f = self.fixture
        original_response = f.http_handler
        async def response(request):
            result = await original_response(request)
            body = result.json()
            second = deepcopy(body['output'][0])
            second['call_id'] = 'provider_second'
            body['output'].append(second)
            return httpx.Response(200, json=body)
        f.http_handler = response
        original_stage = f.journal.stage_approval
        expires = f.scheduler.clock() + timedelta(seconds=300)
        def stage(*args, **kwargs):
            return original_stage(*args, **kwargs, expires_at=expires.isoformat())
        with patch.object(f.journal, 'stage_approval', stage):
            position = await self.waiting()
        f.scheduler.clock = lambda: expires + timedelta(seconds=1)
        binding = position.waits[0].binding
        self.human.reconcile_control(f.identity, binding)
        with patch.object(WindowsWorkspace, 'write_file', side_effect=AssertionError('expired group cannot write')):
            position = await self.coordinator.resume(position, self.segment(), self.human.pending_intent(f.identity, binding))
            values = await self.finish(position)
        self.assertEqual(values['tool_cycle_result'], 'needs_sync')
        with f.db.transaction() as tx:
            mapping = self.cycle._mapping(tx, f.identity, self.group, self.group.call_ids[1])
        prepared = await self.cycle._prepare(f.identity, mapping)
        with self.assertRaisesRegex(AdmissionDenied, 'TOOL_CALL_CLOSED'):
            self.gateway.plan(prepared)
        with f.db.snapshot() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM tool_group_closures').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM tool_calls').fetchone()[0], 1)
            self.assertEqual(tuple(db.execute('SELECT status,settled FROM approvals').fetchone()), ('expired', 1))
            self.assertEqual(db.execute('SELECT status FROM runs').fetchone()[0], 'running')


if __name__ == '__main__':
    unittest.main()
