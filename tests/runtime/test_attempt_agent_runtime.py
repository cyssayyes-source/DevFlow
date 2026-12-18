"""Actual loop-only graph preparation, request, adoption and replay.

The initial Run is an explicit SQL fixture, not a production creation/profile.
GraphCoordinator owns every role origin and active prepared-step verification.
HTTP uses the real ChatModels adapter with an offline transport.
"""

import asyncio
from dataclasses import asdict, replace
from hashlib import sha256
import unittest
from unittest.mock import patch

from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from tests.support.skills import skill_registry
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import decode_graph_document
from devflow.agent.logical_model import preparation
from devflow.agent.logical_run import compile_logical_run_graph
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.models.attempt_providers import ADAPTER_VERSION
from devflow.infrastructure.sqlite.repositories.accounting import read_loop_accounting
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.agent_sources import AgentSourceService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelProtocol
from devflow.application.runs.graph import GraphPosition
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.application.models.ports import ModelBinding
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_attempt_dispatch as dispatch_support
from tests.runtime import test_logical_preparation as preparation_support
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


setUpModule = dispatch_support.setUpModule


class AttemptAgentRuntimeTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    gateway_protocol = ModelProtocol.ATTEMPT_V1

    def setUp(self):
        preparation_support.LogicalPreparationTests.setUp(self)
        self.criterion = self.requirements.acceptance[0]
        self.question_before_plan = False
        self.segment_count = 0
        self.drivers = []
        self.path = self.root / "attempt-runtime.sqlite3"

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def rebuild_runtime(self):
        self.profile = dict(self.profile, adapter_version=ADAPTER_VERSION)
        self.model = ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.profile)
        self.policy = replace(self.policy, profile_sha256=sha256(canonical_bytes(self.profile)).hexdigest())
        super().rebuild_runtime()

    def driver_factory(self, identity):
        graph = compile_logical_run_graph(self.runtime, self.saver, logical_runtime=self.runtime,
            retry_resolver=self.runtime.model_retries, max_tool_calls=1)
        self.driver = DurableGraphAdapter(graph, self.saver, identity)
        self.drivers.append(self.driver)
        return self.driver

    def coordinator_for_store(self):
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory,
            human=self.human, inputs=self.runtime.inputs)

    async def start_graph(self):
        self.coordinator_for_store()
        self.position = await self.coordinator.start(self.identity, self.segment(), {
            "identity": asdict(self.identity), "trigger_ref": "loop_trigger",
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
        })

    async def until(self, predicate):
        for _ in range(40):
            if predicate(self.position):
                return self.position
            await self.next_segment()
        self.fail(f"Actual graph did not reach expected boundary: {self.position}")

    async def close_graph(self):
        self.assertTrue(await self.gateway.drain(timeout=5))
        self.assertTrue(await self.coordinator.drain_cleanup())
        for driver in self.drivers:
            proof = await driver.stop_and_drain(timeout=5)
            self.assertTrue(proof.driver_stopped and proof.writers_stopped)
        self.drivers.clear()

    def rows(self, table):
        with self.db.snapshot() as db:
            return [dict(row) for row in db.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]

    def preparations(self):
        return [preparation(loads(row["response_body"])["preparation"])
                for row in self.rows("command_receipts") if row["scope"] == "logical_step:loop"]

    def accounting(self):
        with self.db.snapshot() as db:
            return read_loop_accounting(db, self.identity.run_id)

    async def checkpoint_rows(self):
        return tuple([tuple(await self.saver.conn.execute_fetchall(
            "SELECT * FROM " + table + " ORDER BY rowid")) for table in ("checkpoints", "writes")])

    async def test_actual_role_chain_reopens_then_stops_before_third_model(self):
        async with open_checkpoint_store(self.path) as self.saver:
            try:
                await self.start_graph()
                position = await self.until(lambda p: p.tasks and p.tasks[-1].node == "request_once")
                original = self.preparations()[0]
                self.assertIsInstance(original, PreparedLogicalModel)
                self.assertEqual(original.ordinal, 1)
                self.assertEqual((self.requests, self.credential_reads), ([], []))
                before = self.rows("command_receipts")
                checkpoints = await self.checkpoint_rows()
            finally:
                await self.close_graph()
        self.rebuild_runtime()
        async with open_checkpoint_store(self.path) as self.saver:
            try:
                self.coordinator_for_store()
                self.assertEqual(await self.driver_factory(self.identity).inspect(), position)
                with patch.object(self.runtime, "_build", side_effect=AssertionError("Rebuilt original context")):
                    self.assertEqual(await self.runtime.prepare_logical_model_step(self.identity, original.request), original)
                self.assertEqual(self.rows("command_receipts"), before)
                self.assertEqual(await self.checkpoint_rows(), checkpoints)
                with patch.object(self.runtime, "loop_snapshot", side_effect=AssertionError("Old cumulative policy")), \
                        patch.object(self.runtime.model_retries, "resolve_model_retry", side_effect=AssertionError("No retry in this case")):
                    await self.until(lambda p: p.next_nodes == ("loop_limit_gate",))
                proof = await StoppedModelLoopReader(self.driver).inspect_model_loop_limit(self.position)
                prepared = self.preparations()
                self.assertEqual([item.ordinal for item in prepared[:2]], [1, 2])
                self.assertIsInstance(prepared[-1], ModelLoopLimit)
                self.assertEqual(proof.limit, prepared[-1])
                self.assertEqual((proof.limit.consumed_loops, proof.limit.max_loops), (2, 2))
                self.assertEqual(proof.limit.request.role, "evaluator")
                self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
                self.assertEqual(len(self.credential_reads), 2)
                self.assertEqual([row["kind"] for row in self.rows("role_candidates")], ["plan_proposal", "step_candidate"])
                self.assertEqual(len(self.rows("agent_plans")), 1)
                self.assertEqual(len(self.rows("model_steps")), 2)
                attempts = self.rows("model_attempts")
                self.assertEqual(len(attempts), 2)
                for attempt in attempts:
                    request, result = loads(attempt["request"]), loads(attempt["result"])
                    validate_attempt_request(request)
                    validate_attempt_result(result, request=request)
                    self.assertEqual((request["attempt_no"], attempt["status"]), (1, "completed"))
                    self.assertTrue(attempt["local_retirement_ref"])
                replay = self.rows("model_replay_sources")
                self.assertEqual(len(replay), 1)
                self.assertEqual(replay[0]["model_step_id"], original.step.model_step_id)
                self.assertEqual(loads(replay[0]["document"])["binding"]["request"]["contract_version"], "model-attempt.v1")
                accounting = self.accounting()
                self.assertEqual((accounting["consumed"]["logical_steps"], accounting["consumed"]["model_attempts"],
                                  accounting["consumed"]["tokens"]), (2, 2, 40))
                self.assertEqual(accounting["reserved"], {"tokens": 0, "active_seconds": 0.0})
                segments = self.rows("graph_segments")
                self.assertTrue(all(row["status"] == "settled" for row in segments))
                for request in self.rows("agent_role_requests"):
                    origin = decode_graph_document(request["origin"].encode(), expected_type=GraphPosition)
                    self.assertEqual(origin.identity, self.identity)
                    self.assertEqual(origin.next_nodes, ("prepare_role",))
                    self.assertEqual(sum(row["operation"] == "advance" and loads(row["request"])["expected"] == loads(request["origin"])
                                         for row in segments), 1)
                before = self.rows("command_receipts"), self.rows("run_events"), self.rows("artifacts"), attempts
                with patch.object(self.runtime, "_build", side_effect=AssertionError("Limit built new context")):
                    self.assertEqual(await self.runtime.prepare_logical_model_step(self.identity, proof.limit.request), proof.limit)
                self.assertEqual((self.rows("command_receipts"), self.rows("run_events"), self.rows("artifacts"),
                                  self.rows("model_attempts")), before)
                with self.db.snapshot() as db:
                    self.assertEqual(tuple(db.execute("SELECT status,result_message_id FROM runs WHERE id='loop'").fetchone()),
                                     ("running", None))
                    self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims WHERE run_id='loop'").fetchone()[0], 1)
            finally:
                await self.close_graph()

    def test_new_protocol_still_requires_original_shared_services(self):
        self.assertIs(self.runtime.gateway, self.gateway)
        other = AgentSourceService(self.scheduler, self.store,
            skill_sources=skill_registry(self.scheduler.database), catalog=self.catalog_manager.metadata)
        with self.assertRaisesRegex(ValueError, "actual shared"):
            AgentRuntimeService(self.scheduler, self.store, sources=other, gateway=self.gateway, tools=self.tools)
        with patch.object(self.gateway, "protocol", ModelProtocol.FROZEN_V2):
            with self.assertRaisesRegex(ValueError, "actual shared"):
                AgentRuntimeService(self.scheduler, self.store, sources=self.sources, gateway=self.gateway, tools=self.tools)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))
