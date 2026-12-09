"""Original state11 adopted input through the actual Gateway and role ledger."""

import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.agent.adopted_successor_run import compile_compaction_adopted_run_graph
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.decisions import AcceptanceCriterion
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.compaction_adoption import CompactionAdoptionService
from devflow.runtime.compaction_adoption_records import load_adoption_record
from devflow.runtime.compaction_execution import ActiveSuccessorAdoption
from devflow.runtime.compaction_successor_steps import ActiveSuccessorPreparation
from devflow.runtime.model_dispatch import GenericModelDispatch, SuccessorModelDispatch
from devflow.runtime.model_retry import ModelRetryService
from devflow.runtime.models import ModelGateway
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from tests.runtime.test_agent_runtime import AgentRuntimeFixture
from tests.runtime import test_compaction_execution as compaction_support
from tests.runtime.test_successor_preparation_live import SuccessorPreparationFixture


class SuccessorExecutionFixture(SuccessorPreparationFixture):
    graph_version = ADOPTED_GRAPH_VERSION
    state_schema_version = ADOPTED_STATE_VERSION
    dispatch_timeout_seconds = 30

    def setUp(self):
        super().setUp()
        self.question_before_plan = False
        self.criterion = AcceptanceCriterion("coherent", "semantic", "original_request")

    def rebuild_runtime(self):
        super().rebuild_runtime()
        summary = self.dispatch
        successor = SuccessorModelDispatch(self.sources, scheduler=self.scheduler,
            artifacts_factory=self.artifacts, credentials_factory=self.credentials,
            http_transport_factory=self.http_transport)

        def dispatch(request):
            return summary if request["step"]["role"] == "compactor" else successor

        self.successor_dispatch = successor
        self.gateway = ModelGateway(self.db, self.scheduler, self.store,
            lambda request: dispatch(request).factory(request), protocol=self.gateway_protocol,
            source_check=self.sources.source_check, tool_check=self.sources.tool_check,
            provider_check=lambda request, provider: dispatch(request).check(request, provider),
            checkpoint_check=self.checkpoint_check, compaction_checkpoint_check=self.compaction_checkpoint,
            successor_checkpoint_check=self.successor_checkpoint, clock=lambda: self.now, jitter=lambda: 0)
        self.runtime = AgentRuntimeService(self.scheduler, self.store, sources=self.sources,
                                           gateway=self.gateway, tools=self.tools)
        self.retries = ModelRetryService(self.gateway, self.sources,
            compaction_checkpoint_check=self.retry_checkpoint,
            successor_checkpoint_check=self.successor_retry_checkpoint)
        self.addAsyncCleanup(self.drain_gateway, self.gateway)

    def driver_factory(self, identity):
        self.successor_active = ActiveSuccessorPreparation(self.coordinator, self.runtime)
        self.successor_adoption = ActiveSuccessorAdoption(self.coordinator, self.runtime)
        graph = compile_compaction_adopted_run_graph(self.runtime, self.saver,
            logical_runtime=self.runtime, retry_resolver=self, compaction_runtime=self.active,
            successor_runtime=self.successor_active, adoption_runtime=self.successor_adoption,
            max_tool_calls=1)
        self.driver = DurableGraphAdapter(graph, self.saver, identity)
        self.addAsyncCleanup(self.stop_driver, self.driver)
        return self.driver

    async def successor_checkpoint(self, identity, link):
        return await self.coordinator.verify_successor_step(identity, link)

    async def successor_retry_checkpoint(self, identity, link, outcome):
        return await self.coordinator.verify_successor_step(identity, link, outcome=outcome)

    def response(self, spec, request):
        if spec.document()["role"] == "compactor":
            return compaction_support.CompactionExecutionTests.response(self, spec, request)
        if getattr(self, "retry_successor", False) and not any(role == "planner" for role, _ in self.requests):
            self.requests.append(("planner", request))
            return httpx.Response(429, headers={"retry-after": "60"}, json={"error": {
                "message": "offline original retry", "type": "rate_limit_error"}})
        return AgentRuntimeFixture.response(self, spec, request)

    async def adopted(self):
        await self.pending()
        await self.at_child("successor_adoption_gate")
        before = self.rows("model_attempts", "model_steps", "budget_accounts", "command_receipts", "artifacts")
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_SUCCESSOR_NOT_ADOPTED"):
            await self.gateway.request_once(self.identity, self.successor_receipt().step)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.adoptions = CompactionAdoptionService(self.coordinator, self.runtime)
        self.adoption = await self.adoptions.adopt(self.position)
        return self.adoption

    def successor_attempts(self):
        with self.db.snapshot() as connection:
            return [dict(row) for row in connection.execute(
                "SELECT * FROM model_attempts WHERE model_step_id=? ORDER BY attempt_no",
                (self.successor.request.request_id,))]

    async def to_role_candidate(self):
        for _ in range(4):
            with self.db.snapshot() as connection:
                row = connection.execute("SELECT * FROM agent_decisions WHERE model_step_id=?",
                    (self.successor.request.request_id,)).fetchone()
            if row is not None:
                return dict(row)
            await self.next_segment()
        attempts = [(item["status"], item["error_code"], loads(item["result"]))
                    for item in self.successor_attempts()]
        self.fail(f"Original successor did not register its role decision: {self.position}; {attempts}")


class SuccessorExecutionTests(SuccessorExecutionFixture, unittest.IsolatedAsyncioTestCase):
    async def test_original_adopted_successor_sends_and_registers_its_role_once(self):
        adopted = await self.adopted()
        original = self.rows("agent_role_requests", "generic_context_assemblies", "compaction_successors",
            "compaction_adoptions", "compaction_ready", "agent_context_bindings", "agent_context_snapshots")
        prepared = self.successor_receipt()
        await self.at_child("request_once")
        before = self.rows("model_attempts", "model_steps", "budget_accounts", "command_receipts", "artifacts")
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ACTIVE_DRIVER_REQUIRED"):
            await self.gateway.request_once(self.identity, prepared.step)
        self.assertEqual(self.rows(*before), before)
        with patch.object(self.runtime, "_build", side_effect=AssertionError("Rebuilt successor input")):
            await self.next_segment()
            decision = await self.to_role_candidate()
        self.assertEqual(decision["model_step_id"], prepared.step.model_step_id)
        self.assertEqual(decision["role"], prepared.request.role)
        attempts = self.successor_attempts()
        self.assertEqual(len(attempts), 1, [(item["status"], item["error_code"]) for item in attempts])
        attempt = attempts[0]
        self.assertEqual((attempt["status"], attempt["charged_tokens"], attempt["measurement_quality"]),
                         ("completed", 20, "measured"))
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual(self.rows(*original), original)
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner"])
        self.assertEqual([item.closes for item in self.transports], [1, 1])
        root = await self.driver.graph.aget_state(self.driver.config)
        self.assertEqual(root.values["model_request"], asdict(self.successor.compaction.original_request))
        with self.db.transaction() as tx:
            self.assertEqual(load_adoption_record(tx, self.identity, self.successor.request), adopted)
            self.assertIsNone(tx.execute("SELECT 1 FROM agent_role_requests WHERE id=?",
                (self.successor.request.request_id,)).fetchone())
            self.assertIsNone(tx.execute("SELECT 1 FROM generic_context_assemblies WHERE assembly_id=?",
                (self.successor.request.request_id,)).fetchone())
        before = self.rows("model_steps", "model_attempts", "model_retirements", "role_candidates", "agent_decisions",
                           "budget_accounts", "run_events", "command_receipts", "artifacts")
        replay = await self.gateway.request_once(self.identity, prepared.step)
        repeated = await self.runtime.load_role_decision(self.identity, replay)
        self.assertEqual(repeated.source.model_step_id, prepared.step.model_step_id)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_final_send_rechecks_current_sources_after_original_factory(self):
        await self.adopted()
        await self.at_child("request_once")
        factory = self.gateway._factory
        reached = []

        def invalidate(request):
            default = GenericModelDispatch(self.sources, artifacts_factory=self.artifacts,
                credentials_factory=self.credentials, http_transport_factory=self.http_transport)
            with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_ASSEMBLY_NOT_REGISTERED"):
                default.factory(request)
            owned = factory(request)
            with self.db.transaction() as tx:
                self.sources.invalidate(tx, run_id=self.identity.run_id, source_id="loop_trigger",
                    expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
                tx.commit()
            reached.append(owned)
            return owned

        with patch.object(self.gateway, "_factory", side_effect=invalidate):
            await self.next_segment()
        attempt, = self.successor_attempts()
        self.assertEqual(len(reached), 1)
        self.assertEqual((attempt["charged_tokens"], attempt["measurement_quality"]), (0, "measured"))
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual([role for role, _ in self.requests], ["compactor"])
        self.assertEqual([item.closes for item in self.transports], [1, 1])
        self.assertEqual(self.rows("role_candidates")["role_candidates"], [])
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)

    async def test_cancelled_waiter_and_original_stop_join_successor_close_before_retirement(self):
        await self.adopted()
        await self.at_child("request_once")
        self.close_entered, self.close_release = asyncio.Event(), asyncio.Event()
        owner = asyncio.create_task(self.coordinator.advance(self.position, self.segment()))

        async def passive():
            return await asyncio.shield(owner)

        caller = asyncio.create_task(passive())
        try:
            await asyncio.wait_for(self.close_entered.wait(), 90)
            caller.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await caller
            self.gateway.signal_stop(self.identity)
            self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0.05))
            self.assertFalse(owner.done())
            attempt, = self.successor_attempts()
            self.assertIsNone(attempt["local_retirement_ref"])
            self.assertNotEqual(attempt["status"], "completed")
            with self.db.snapshot() as connection:
                self.assertIsNotNone(connection.execute("SELECT 1 FROM workspace_claims WHERE run_id=?",
                    (self.identity.run_id,)).fetchone())
                self.assertGreater(connection.execute("SELECT reserved_tokens FROM budget_accounts WHERE run_id=?",
                    (self.identity.run_id,)).fetchone()[0], 0)
            with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                self.coordinator.capture_idle()
        finally:
            self.close_release.set()
            await asyncio.gather(caller, return_exceptions=True)
            self.position = await asyncio.shield(owner)
        self.assertTrue(await self.gateway.drain_run(self.identity, timeout=5))
        attempt, = self.successor_attempts()
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual(attempt["charged_tokens"], 20)
        self.assertEqual([item.closes for item in self.transports], [1, 1])
        self.assertEqual(self.rows("role_candidates")["role_candidates"], [])
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_original_retry_reuses_step_and_adoption_without_counting_or_new_request(self):
        await self.adopted()
        self.retry_successor = True
        prepared = self.successor_receipt()
        await self.at_child("request_once")
        await self.next_segment()
        await self.at_child("retry_gate")
        attempt, = self.successor_attempts()
        self.assertEqual(attempt["status"], "failed")
        self.assertEqual(attempt["error_code"], "MODEL_RATE_LIMITED")
        self.assertIsNotNone(attempt["local_retirement_ref"])
        before = self.rows("model_steps", "model_attempts", "budget_accounts", "compaction_adoptions")
        await self.next_segment()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.position.tasks[-1].node, "retry_gate")
        self.retries = ModelRetryService(self.gateway, self.sources,
            compaction_checkpoint_check=self.retry_checkpoint,
            successor_checkpoint_check=self.successor_retry_checkpoint)
        self.now = datetime.fromisoformat(attempt["retry_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
        await self.at_child("request_once")
        await self.next_segment()
        await self.to_role_candidate()
        self.assertEqual(self.successor_receipt(), prepared)
        self.assertEqual([(item["attempt_no"], item["status"]) for item in self.successor_attempts()],
                         [(1, "failed"), (2, "completed")])
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner", "planner"])
        self.assertEqual([item.closes for item in self.transports], [1, 1, 1])
        self.assertEqual(self.health.snapshot().status, "healthy")


if __name__ == "__main__":
    unittest.main()
