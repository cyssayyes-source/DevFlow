"""State12 original-input fallback through the real Gateway and role ledger."""

import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.agent.decisions import AcceptanceCriterion
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.model_dispatch import FallbackModelDispatch, GenericModelDispatch
from devflow.runtime.model_retry import ModelRetryService
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from tests.runtime.test_agent_runtime import AgentRuntimeFixture
from tests.runtime import test_compaction_execution as compaction_support
from tests.runtime.test_fallback_preparation import _Fixture as PreparationFixture


class FallbackExecutionFixture(PreparationFixture):
    def setUp(self):
        super().setUp()
        self.question_before_plan = False
        self.criterion = AcceptanceCriterion("coherent", "semantic", "original_request")

    def rebuild_runtime(self):
        super().rebuild_runtime()
        summary = self.dispatch
        fallback = FallbackModelDispatch(self.sources, scheduler=self.scheduler,
            artifacts_factory=self.artifacts, credentials_factory=self.credentials,
            http_transport_factory=self.http_transport)

        def dispatch(request):
            return summary if request["step"]["role"] == "compactor" else fallback

        self.fallback_dispatch = fallback
        self.gateway = ModelGateway(self.db, self.scheduler, self.store,
            lambda request: dispatch(request).factory(request), protocol=self.gateway_protocol,
            source_check=self.sources.source_check, tool_check=self.sources.tool_check,
            provider_check=lambda request, provider: dispatch(request).check(request, provider),
            checkpoint_check=self.checkpoint_check, compaction_checkpoint_check=self.compaction_checkpoint,
            fallback_checkpoint_check=self.fallback_checkpoint, clock=lambda: self.now, jitter=lambda: 0)
        self.runtime = AgentRuntimeService(self.scheduler, self.store, sources=self.sources,
            gateway=self.gateway, tools=self.tools)
        self.retries = self.retry_service()
        self.addAsyncCleanup(self.drain_gateway, self.gateway)

    def retry_service(self):
        return ModelRetryService(self.gateway, self.sources, compaction_checkpoint_check=self.retry_checkpoint,
            fallback_checkpoint_check=self.fallback_retry_checkpoint)

    async def fallback_checkpoint(self, identity, prepared):
        return await self.coordinator.verify_fallback_step(identity, prepared)

    async def fallback_retry_checkpoint(self, identity, prepared, outcome):
        return await self.coordinator.verify_fallback_step(identity, prepared, outcome=outcome)

    def response(self, spec, request):
        if spec.document()["role"] == "compactor":
            return compaction_support.CompactionExecutionTests.response(self, spec, request)
        if getattr(self, "retry_fallback", False) and not any(role == "planner" for role, _ in self.requests):
            self.requests.append(("planner", request))
            return httpx.Response(429, headers={"retry-after": "60"}, json={"error": {
                "message": "offline original retry", "type": "rate_limit_error"}})
        return AgentRuntimeFixture.response(self, spec, request)

    async def prepared_fallback(self):
        await self.at_preparation()
        await self.next_segment()
        self.assertEqual(self.position.tasks[-1].node, "request_once")
        return self.receipt()

    def fallback_attempts(self):
        with self.db.snapshot() as connection:
            return [dict(row) for row in connection.execute(
                "SELECT * FROM model_attempts WHERE model_step_id=? ORDER BY attempt_no",
                (self.receipt().step.model_step_id,))]

    async def to_role_candidate(self):
        for _ in range(4):
            with self.db.snapshot() as connection:
                row = connection.execute("SELECT * FROM agent_decisions WHERE model_step_id=?",
                    (self.receipt().step.model_step_id,)).fetchone()
            if row is not None:
                return dict(row)
            await self.next_segment()
        self.fail(f"Fallback did not register its role: {self.position}; "
                  f"{[(item['status'], item['error_code']) for item in self.fallback_attempts()]}")

    def invalidate_source(self):
        with self.db.transaction() as tx:
            self.sources.invalidate(tx, run_id=self.identity.run_id, source_id="loop_trigger",
                expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
            tx.commit()


class FallbackExecutionTests(FallbackExecutionFixture, unittest.IsolatedAsyncioTestCase):
    async def test_original_fallback_sends_and_registers_role_once(self):
        prepared = await self.prepared_fallback()
        before = self.rows("model_steps", "model_attempts", "command_receipts", "artifacts")
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ACTIVE_DRIVER_REQUIRED"):
            await self.gateway.request_once(self.identity, prepared.step)
        self.assertEqual(self.rows(*before), before)
        original = self.rows("agent_role_requests", "generic_context_assemblies", "compaction_fallbacks",
            "compaction_ready", "agent_context_bindings", "agent_context_snapshots")
        with patch.object(self.runtime, "_build", side_effect=AssertionError("Rebuilt original fallback input")):
            await self.next_segment()
            decision = await self.to_role_candidate()
        self.assertEqual((decision["model_step_id"], decision["role"]),
                         (prepared.step.model_step_id, prepared.request.role))
        attempt, = self.fallback_attempts()
        self.assertEqual((attempt["status"], attempt["charged_tokens"], attempt["measurement_quality"]),
                         ("completed", 20, "measured"))
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual(self.rows(*original), original)
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner"])
        self.assertEqual([item.closes for item in self.transports], [1, 1])
        root = await self.driver.graph.aget_state(self.driver.config)
        self.assertEqual(root.values["model_request"], asdict(prepared.request))
        before = self.rows("model_steps", "model_attempts", "model_retirements", "role_candidates", "agent_decisions",
                           "budget_accounts", "run_events", "command_receipts", "artifacts")
        outcome = await self.gateway.request_once(self.identity, prepared.step)
        repeated = await self.runtime.load_role_decision(self.identity, outcome)
        self.assertEqual(repeated.source.model_step_id, prepared.step.model_step_id)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_fallback:loop'")
            tx.commit()
        with self.assertRaises(StorageError):
            self.gateway.decision_source(self.identity, outcome)
        with self.assertRaises(StorageError):
            self.roles.prepare(self.identity, outcome)
        with self.assertRaises(StorageError):
            await self.runtime.load_role_decision(self.identity, outcome)
        self.assertEqual(len(self.requests), 2)

    async def test_retry_wait_ready_reuses_original_preparation_and_input(self):
        prepared = await self.prepared_fallback()
        self.retry_fallback = True
        await self.next_segment()
        await self.at_child("retry_gate")
        failed, = self.fallback_attempts()
        self.assertEqual((failed["status"], failed["error_code"]), ("failed", "MODEL_RATE_LIMITED"))
        before = self.rows("model_steps", "model_attempts", "budget_accounts", "compaction_fallbacks")
        await self.next_segment()
        self.assertEqual(self.position.tasks[-1].node, "retry_gate")
        self.assertEqual(self.rows(*before), before)
        self.retries = self.retry_service()
        self.now = datetime.fromisoformat(failed["retry_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
        await self.at_child("request_once")
        await self.next_segment()
        await self.to_role_candidate()
        self.assertEqual(self.receipt(), prepared)
        self.assertEqual([(item["attempt_no"], item["status"]) for item in self.fallback_attempts()],
                         [(1, "failed"), (2, "completed")])
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner", "planner"])
        self.assertEqual([item.closes for item in self.transports], [1, 1, 1])
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_retry_source_supersession_does_not_send_or_recount(self):
        prepared = await self.prepared_fallback()
        self.retry_fallback = True
        await self.next_segment()
        await self.at_child("retry_gate")
        self.invalidate_source()
        before = self.rows("model_attempts", "model_retirements", "artifacts")
        await self.next_segment()
        self.assertEqual(self.rows(*before), before)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT status FROM model_steps WHERE id=?", (prepared.step.model_step_id,)).fetchone()
            decisions = [loads(item[0])["resolution"]["disposition"] for item in connection.execute(
                "SELECT response_body FROM command_receipts WHERE scope=?", ("model_retry:" + self.fallback_attempts()[0]["id"],))]
        self.assertEqual(row[0], "superseded")
        self.assertEqual(decisions, ["superseded"])
        self.assertEqual(self.receipt(), prepared)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_final_send_fences_source_changes_and_generic_dispatch_refuses_fallback(self):
        await self.prepared_fallback()
        factory = self.gateway._factory
        reached = []

        def invalidate(request):
            default = GenericModelDispatch(self.sources, artifacts_factory=self.artifacts,
                credentials_factory=self.credentials, http_transport_factory=self.http_transport)
            with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_FALLBACK_DISPATCH_NOT_ENABLED"):
                default.factory(request)
            self.assertEqual(len(self.transports), 1)
            owned = factory(request)
            self.invalidate_source()
            reached.append(owned)
            return owned

        with patch.object(self.gateway, "_factory", side_effect=invalidate):
            await self.next_segment()
        attempt, = self.fallback_attempts()
        self.assertEqual(len(reached), 1)
        self.assertEqual((attempt["charged_tokens"], attempt["measurement_quality"]), (0, "measured"))
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual([role for role, _ in self.requests], ["compactor"])
        self.assertEqual([item.closes for item in self.transports], [1, 1])
        self.assertEqual(self.rows("role_candidates")["role_candidates"], [])
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_corrupt_original_receipt_faults_before_provider_allocation(self):
        await self.prepared_fallback()
        with self.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='compaction_fallback:loop'")
            tx.commit()
        before = self.rows("model_attempts", "model_retirements", "artifacts", "budget_accounts")
        with self.assertRaises(StorageError):
            await self.next_segment()
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual([item.closes for item in self.transports], [1])
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    async def test_cancelled_waiter_keeps_original_close_and_retirement_owned(self):
        await self._close_boundary(change_epoch=False)

    async def test_original_fees_retire_after_epoch_changes_without_adoption(self):
        await self._close_boundary(change_epoch=True)

    async def _close_boundary(self, *, change_epoch):
        prepared = await self.prepared_fallback()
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
            attempt, = self.fallback_attempts()
            self.assertIsNone(attempt["local_retirement_ref"])
            with self.db.transaction() as tx:
                self.assertIsNotNone(tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=?", (self.identity.run_id,)).fetchone())
                self.assertGreater(tx.execute("SELECT reserved_tokens FROM budget_accounts WHERE run_id=?", (self.identity.run_id,)).fetchone()[0], 0)
                if change_epoch:
                    tx.execute("UPDATE runs SET execution_epoch=execution_epoch+1 WHERE id=?", (self.identity.run_id,))
                tx.commit()
            with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                self.coordinator.capture_idle()
        finally:
            self.close_release.set()
            await asyncio.gather(caller, return_exceptions=True)
            result, = await asyncio.gather(owner, return_exceptions=True)
        if not change_epoch:
            self.assertNotIsInstance(result, BaseException)
            self.position = result
        if change_epoch:
            self.assertFalse(await self.gateway.drain_run(self.identity, timeout=5))
            self.assertTrue(await self.gateway.drain(timeout=5))
            self.assertFalse(any(not task.done() for task in self.gateway._tasks))
            with self.db.transaction() as tx:
                with self.assertRaisesRegex(AdmissionDenied, "MODEL_RETIREMENT_UNVERIFIED"):
                    self.gateway.retirement_check(tx, self.identity)
            with self.assertRaisesRegex(AdmissionDenied, "LOGICAL_MODEL_IDENTITY_CONFLICT"):
                await self.gateway.request_once(self.identity, prepared.step)
        else:
            self.assertTrue(await self.gateway.drain_run(self.identity, timeout=5))
        attempt, = self.fallback_attempts()
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual(attempt["charged_tokens"], 20)
        self.assertEqual([item.closes for item in self.transports], [1, 1])
        self.assertEqual(self.rows("role_candidates")["role_candidates"], [])
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(self.health.snapshot().status, "healthy")


if __name__ == "__main__":
    unittest.main()
