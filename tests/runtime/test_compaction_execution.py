"""Explicit compactor dispatch over real sources, SQLite and offline ChatModels."""

import asyncio
from datetime import datetime, timedelta
import sqlite3
from threading import Event
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from tests.support.skills import skill_registry
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.agent_sources import AgentSourceService
from devflow.runtime.approval_display import ApprovalDisplayService, ApprovalRedactionPolicy
from devflow.runtime.compaction_model import StoppedCompactionExchange
from devflow.runtime.compaction_preparation import CompactionPreparationService
from devflow.runtime.human import HumanWaitService
from devflow.runtime.model_dispatch import CompactionModelDispatch
from devflow.runtime.model_retry import ModelRetryService
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from devflow.runtime.role_candidates import RoleCandidateService
from devflow.runtime.tool_cycle import ToolCallVerifier, ToolCycleService
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes
from tests.context import test_compaction_exchange as exchange_support
from tests.runtime import test_compaction_model as preparation_support
from tests.runtime import test_stopped_compaction as source_support


class CompactionExecutionTests(source_support._StoppedCompactionFixture, unittest.IsolatedAsyncioTestCase):
    graph_version = COMPACTION_GRAPH_VERSION
    state_schema_version = COMPACTION_STATE_VERSION
    gateway_protocol = ModelProtocol.ATTEMPT_V1
    adapter_version = "langchain_attempt_v1"
    driver_factory = preparation_support.CompactionModelTests.driver_factory
    asyncSetUp = preparation_support.CompactionModelTests.asyncSetUp
    register_request = preparation_support.CompactionModelTests.register_request
    at_child = preparation_support.CompactionModelTests.at_child
    logical_receipt = preparation_support.CompactionModelTests.logical_receipt
    accounting = preparation_support.CompactionModelTests.accounting

    async def drain_gateway(self, gateway):
        if getattr(self, "expected_unretired", False):
            self.assertFalse(await gateway.drain(timeout=5))
            self.assertFalse(any(not task.done() for task in gateway._tasks))
        else:
            self.assertTrue(await gateway.drain(timeout=5))

    def rebuild_runtime(self):
        self.sources = AgentSourceService(self.scheduler, self.store,
            skill_sources=skill_registry(self.scheduler.database), catalog=self.catalog_manager.metadata)
        self.roles = RoleCandidateService(self.scheduler, self.store,
            context=self.sources.role_context, source_check=self.sources.source_check,
            question_source_check=self.sources.question_source_check)
        self.verifier = ToolCallVerifier(self.roles, self.sources.source_check)
        self.tool_gateway = ReadOnlyToolGateway(self.scheduler, self.service, self.catalog_manager.metadata,
            self.store, bindings=self.tool_bindings, call_check=self.verifier)
        self.human = HumanWaitService(self.scheduler, self.store, question_source_check=self.roles.question_check)
        self.display = ApprovalDisplayService(self.db, self.store, self.store, policy=ApprovalRedactionPolicy("fixture-v1", 1))
        self.tools = ToolCycleService(self.scheduler, self.roles, self.tool_gateway, self.human, self.store,
            verifier=self.verifier, display=self.display)
        self.dispatch = CompactionModelDispatch(self.sources, scheduler=self.scheduler,
            artifacts_factory=self.artifacts, credentials_factory=self.credentials,
            http_transport_factory=self.http_transport)
        self.gateway = ModelGateway(self.db, self.scheduler, self.store, self.dispatch.factory,
            protocol=self.gateway_protocol, source_check=self.sources.source_check, tool_check=self.sources.tool_check,
            provider_check=self.dispatch.check, checkpoint_check=self.checkpoint_check,
            compaction_checkpoint_check=self.compaction_checkpoint)
        self.runtime = AgentRuntimeService(self.scheduler, self.store, sources=self.sources, gateway=self.gateway, tools=self.tools)
        self.retries = ModelRetryService(self.gateway, self.sources, compaction_checkpoint_check=self.retry_checkpoint)
        self.addAsyncCleanup(self.drain_gateway, self.gateway)

    async def compaction_checkpoint(self, identity, request, step):
        return await self.coordinator.verify_compaction_step(identity, request, step)

    async def retry_checkpoint(self, identity, request, step, outcome):
        return await self.coordinator.verify_compaction_step(identity, request, step, outcome=outcome)

    async def resolve_model_retry(self, identity, step, outcome):
        return await self.retries.resolve_model_retry(identity, step, outcome)

    async def prepare_summary(self):
        _, request = await self.register_request()
        _, units = await self.original_units()
        self.material = CompactionPreparationService(self.runtime).prepare_material(
            self.identity, request.original_request, unit_ids=units)
        body = {name: [] for name in ("goals", "constraints", "decisions", "unresolved_work", "risks", "omissions")}
        body.update(unresolved_work=[{"text": "Original failed and cancelled work remains unresolved.",
            "excerpt_ids": [item.excerpt_id for item in self.material.material.excerpts]}],
            execution_observations=[item.reference.fact_id for item in self.material.facts
                                    if item.reference.category == "execution"],
            validation_observations=[item.reference.fact_id for item in self.material.facts
                                     if item.reference.category == "validation"],
            quote_ids=[item.quote_id for item in self.material.material.quotations])
        self.summary_text = canonical_bytes(body).decode()
        await self.at_child("request_once")
        return request

    def http_transport(self, spec):
        fixture = self

        class Transport(httpx.MockTransport):
            closes = 0

            async def aclose(self):
                self.closes += 1
                if getattr(fixture, "close_entered", None) is not None:
                    fixture.close_entered.set()
                    await fixture.close_release.wait()
                await super().aclose()

        transport = Transport(lambda request: fixture.response(spec, request))
        self.transports.append(transport)
        return transport

    def response(self, spec, request):
        self.assertEqual(spec.document()["role"], "compactor")
        self.requests.append(("compactor", request))
        if getattr(self, "rate_limit_first", False) and len(self.requests) == 1:
            return httpx.Response(429, headers={"retry-after": "60"},
                                  json={"error": {"message": "offline limit", "type": "rate_limit_error"}})
        result = exchange_support.response("openai", self.summary_text)
        result["model"] = self.profile["model_id"]
        if getattr(self, "partial", False):
            result.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
            result["output"][0]["status"] = "incomplete"
        return httpx.Response(200, json=result)

    async def to_summary_result(self):
        for _ in range(4):
            if self.position.next_nodes in (("compaction_ready",), ("compaction_result",)):
                return self.position
            await self.next_segment()
        if self.position.next_nodes in (("compaction_ready",), ("compaction_result",)):
            return self.position
        self.fail(f"No stopped compactor result: {self.position}")

    def attempt(self):
        with self.db.snapshot() as connection:
            rows = connection.execute("SELECT * FROM model_attempts WHERE run_id='loop' ORDER BY rowid").fetchall()
            self.assertEqual(len(rows), 1, [(row["status"], row["error_code"]) for row in rows])
            return dict(rows[0])

    async def test_original_summary_executes_and_stopped_exchange_is_read_only(self):
        request = await self.prepare_summary()
        await self.to_summary_result()
        self.assertEqual(self.position.next_nodes, ("compaction_ready",))
        original = self.attempt()
        self.assertEqual((original["status"], original["measurement_quality"], original["charged_tokens"]),
                         ("completed", "measured", 20))
        self.assertIsNotNone(original["local_retirement_ref"])
        self.assertIsNotNone(original["local_finished_at"])
        self.assertEqual((len(self.requests), len(self.credential_reads), [item.closes for item in self.transports]), (1, 1, [1]))
        self.assertEqual(self.logical_receipt(request).ordinal, 1)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        before = self.rows("model_steps", "model_attempts", "model_retirements", "command_receipts", "artifacts",
            "agent_role_requests", "role_candidates", "graph_segments", "run_events")
        inspector = StoppedCompactionExchange(self.coordinator, self.runtime)
        with patch.object(self.runtime, "load_role_decision", side_effect=AssertionError("ordinary role adoption")):
            inspected = await inspector.inspect(self.position)
            repeated = await StoppedCompactionExchange(self.coordinator, self.runtime).inspect(self.position)
        self.assertEqual(inspected, repeated)
        self.assertEqual(inspected.proof.request, request)
        self.assertEqual(inspected.exchange.response.summary.facts, self.material.facts)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.rows("role_candidates")["role_candidates"], [])
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def begin_retry(self):
        self.rate_limit_first = True
        self.retry_now = self.now
        self.gateway.clock = lambda: self.retry_now
        request = await self.prepare_summary()
        await self.at_child("retry_gate")
        failed = self.attempt()
        self.assertEqual((failed["status"], failed["error_code"]), ("failed", "MODEL_RATE_LIMITED"))
        self.assertIsNotNone(failed["local_retirement_ref"])
        self.assertIsNotNone(failed["retry_ref"])
        self.assertEqual((len(self.requests), self.logical_receipt(request).ordinal), (1, 1))
        return request, failed

    def retry_resolutions(self, attempt_id):
        with self.db.snapshot() as connection:
            return [loads(row[0])["resolution"] for row in connection.execute(
                "SELECT response_body FROM command_receipts WHERE scope=? ORDER BY rowid",
                ("model_retry:" + attempt_id,))]

    async def test_original_retry_wait_ready_reuses_preparation_and_sends_only_when_due(self):
        request, failed = await self.begin_retry()
        prepared = self.logical_receipt(request)
        await self.next_segment()
        self.assertEqual(self.position.tasks[-1].node, "retry_gate")
        self.assertEqual([item["disposition"] for item in self.retry_resolutions(failed["id"])], ["wait"])
        self.assertEqual(len(self.requests), 1)
        self.retry_now = datetime.fromisoformat(failed["retry_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
        await self.next_segment()
        self.assertEqual(self.position.tasks[-1].node, "request_once")
        self.assertEqual([item["disposition"] for item in self.retry_resolutions(failed["id"])], ["wait", "ready"])
        self.assertEqual(len(self.requests), 1)
        await self.to_summary_result()
        inspected = await StoppedCompactionExchange(self.coordinator, self.runtime).inspect(self.position)
        self.assertEqual(inspected.proof.preparation, prepared)
        self.assertEqual(inspected.proof.retry_resolution.original_outcome.attempt_id, failed["id"])
        with self.db.snapshot() as connection:
            attempts = connection.execute("SELECT id,model_step_id,attempt_no,local_retirement_ref FROM model_attempts "
                                          "WHERE run_id='loop' ORDER BY attempt_no").fetchall()
        self.assertEqual([row["attempt_no"] for row in attempts], [1, 2])
        self.assertEqual({row["model_step_id"] for row in attempts}, {prepared.step.model_step_id})
        self.assertTrue(all(row["local_retirement_ref"] is not None for row in attempts))
        self.assertEqual(self.logical_receipt(request), prepared)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assertEqual((len(self.requests), len(self.credential_reads), [item.closes for item in self.transports]), (2, 2, [1, 1]))
        decision_key = inspected.proof.retry_resolution.decision_ref.removeprefix("retry_decision_")
        scope = "model_retry:" + failed["id"]
        with self.db.transaction() as tx:
            original = tx.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                                  (scope, decision_key)).fetchone()[0]
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope=? AND idempotency_key=?", (scope, decision_key))
            tx.commit()
        try:
            with self.assertRaisesRegex(StorageError, "MODEL_RETRY_RECEIPT_CORRUPT"):
                await StoppedCompactionExchange(self.coordinator, self.runtime).inspect(self.position)
            self.assertEqual(self.health.snapshot().status, "storage_fault")
            self.assertEqual(len(self.requests), 2)
        finally:
            with self.db.transaction() as tx:
                tx.execute("UPDATE command_receipts SET response_body=? WHERE scope=? AND idempotency_key=?",
                           (original, scope, decision_key))
                tx.commit()

    async def test_changed_input_supersedes_original_retry_without_new_model_send(self):
        request, failed = await self.begin_retry()
        prepared = self.logical_receipt(request)
        self.runtime.inputs.guidance("loop", {"kind": "guidance", "text": "Changed summary scope"},
                                     idempotency_key="summary_retry_changed")
        self.retry_now = datetime.fromisoformat(failed["retry_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
        await self.to_summary_result()
        proof = await self.coordinator.inspect_compaction_result(self.position)
        self.assertEqual(self.position.next_nodes, ("compaction_result",))
        self.assertEqual((proof.outcome.kind, proof.retry_resolution.disposition), ("stale", "superseded"))
        self.assertEqual(proof.preparation, prepared)
        self.assertEqual(self.attempt(), failed)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 1)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_ACCEPTED_RESULT_REQUIRED"):
            await StoppedCompactionExchange(self.coordinator, self.runtime).inspect(self.position)

    async def test_complete_but_invalid_summary_is_rejected_without_business_adoption(self):
        request = await self.prepare_summary()
        invalid = loads(self.summary_text)
        invalid["execution_observations"] = []
        self.summary_text = canonical_bytes(invalid).decode()
        await self.to_summary_result()
        self.assertEqual(self.attempt()["status"], "completed")
        before = self.rows("model_steps", "model_attempts", "model_retirements", "command_receipts",
                           "role_candidates", "graph_segments", "artifacts", "run_events")
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_RESPONSE_INVALID"):
            await StoppedCompactionExchange(self.coordinator, self.runtime).inspect(self.position)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual(self.logical_receipt(request).ordinal, 1)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertEqual(self.rows("role_candidates")["role_candidates"], [])

    async def test_partial_summary_keeps_original_usage_and_retirement_without_accepted_exchange(self):
        self.partial = True
        request = await self.prepare_summary()
        await self.at_child("retry_gate")
        attempt = self.attempt()
        self.assertEqual((attempt["status"], attempt["charged_tokens"]), ("failed", 20))
        self.assertIsNotNone(attempt["response_ref"])
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertIsNotNone(attempt["retry_ref"])
        with self.db.snapshot() as connection:
            step = connection.execute("SELECT * FROM model_steps WHERE run_id='loop'").fetchone()
            self.assertIsNone(step["accepted_attempt_id"])
            result = loads(attempt["result"])
            self.assertFalse(result["response_complete"])
            self.assertIsNone(result["continuation_ref"])
        self.assertEqual(self.logical_receipt(request).ordinal, 1)
        self.assertEqual((len(self.requests), len(self.credential_reads), [item.closes for item in self.transports]), (1, 1, [1]))

    async def test_cancel_during_original_close_keeps_claim_and_measurement_until_retired(self):
        request = await self.prepare_summary()
        self.close_entered, self.close_release = asyncio.Event(), asyncio.Event()
        operation = asyncio.create_task(self.next_segment())

        async def wait():
            return await asyncio.shield(operation)

        passive = asyncio.create_task(wait())
        try:
            await asyncio.wait_for(self.close_entered.wait(), 10)
            passive.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await passive
            for _ in range(2):
                self.gateway.signal_stop(self.identity)
                await asyncio.sleep(0)
            self.assertFalse(operation.done())
            self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0.01))
            active = self.attempt()
            self.assertIsNone(active["local_retirement_ref"])
            self.assertIsNone(active["local_finished_at"])
            self.assertGreater(self.accounting()["reserved"]["tokens"], 0)
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id='loop'").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT count(*) FROM model_retirements").fetchone()[0], 0)
        finally:
            self.close_release.set()
            results = await asyncio.gather(operation, passive, return_exceptions=True)
        self.assertNotIsInstance(results[0], BaseException)
        self.assertTrue(await self.gateway.drain_run(self.identity, timeout=5))
        cancelled = self.attempt()
        self.assertEqual((cancelled["status"], cancelled["charged_tokens"]), ("cancelled", 20))
        self.assertIsNotNone(cancelled["response_ref"])
        self.assertIsNotNone(cancelled["local_retirement_ref"])
        self.assertIsNone(cancelled["retry_ref"])
        self.assertEqual(self.accounting()["reserved"]["tokens"], 0)
        self.assertEqual(self.logical_receipt(request).ordinal, 1)
        self.assertEqual((len(self.requests), len(self.credential_reads), [item.closes for item in self.transports]), (1, 1, [1]))
        self.assertEqual(self.rows("role_candidates")["role_candidates"], [])

    async def test_pause_after_attempt_reservation_preserves_the_original_send(self):
        request = await self.prepare_summary()
        factory = self.gateway._factory

        def pause_then_construct(original):
            self.scheduler.set_pause(PauseCommand("loop", 0, "summary_reserved_pause", "pause"))
            return factory(original)

        with patch.object(self.gateway, "_factory", side_effect=pause_then_construct):
            await self.next_segment()
        self.assertEqual(self.attempt()["status"], "completed")
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.assertEqual(self.logical_receipt(request).ordinal, 1)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT pause_status FROM runs WHERE id='loop'").fetchone()[0], "requested")
        self.scheduler.set_pause(PauseCommand("loop", 1, "summary_reserved_continue", "continue"))
        await self.to_summary_result()
        inspected = await StoppedCompactionExchange(self.coordinator, self.runtime).inspect(self.position)
        self.assertEqual(inspected.proof.request, request)
        self.assertEqual(len(self.requests), 1)

    async def test_source_sql_failure_before_construction_faults_and_keeps_unknown_claim(self):
        request = await self.prepare_summary()
        read = self.store.read_internal
        reached = []

        def broken(reference, *, run_id):
            if reference == request.context_ref:
                reached.append(True)
                with self.db.snapshot() as connection:
                    connection.execute("SELECT * FROM missing_original_compaction_input")
            return read(reference, run_id=run_id)

        self.expected_unretired = True
        with patch.object(self.store, "read_internal", side_effect=broken):
            with self.assertRaises(sqlite3.OperationalError):
                await self.next_segment()
        self.assertEqual(reached, [True])
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.gateway._closed)
        self.assertTrue(self.coordinator._closed)
        attempt = self.attempt()
        self.assertEqual(attempt["status"], "unknown")
        self.assertIsNone(attempt["local_retirement_ref"])
        self.assertIsNone(attempt["result"])
        self.assertEqual((self.requests, self.transports, self.credential_reads), ([], [], []))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id='loop'").fetchone()[0], 1)

    async def test_stopped_request_cannot_send_without_the_original_active_proof(self):
        request = await self.prepare_summary()
        prepared = self.logical_receipt(request)
        before = self.rows("model_steps", "model_attempts", "command_receipts", "artifacts", "run_events")
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ACTIVE_DRIVER_REQUIRED"):
            await self.gateway.request_once(self.identity, prepared.step)
        self.assertEqual(self.rows(*before), before)
        self.assertEqual((self.requests, self.transports, self.credential_reads), ([], [], []))

    async def test_stopped_exchange_cancel_retains_original_worker_and_read_gate(self):
        await self.prepare_summary()
        await self.to_summary_result()
        inspector = StoppedCompactionExchange(self.coordinator, self.runtime)
        entered, release = Event(), Event()
        inspect = inspector._inspect
        before = self.rows("model_steps", "model_attempts", "command_receipts", "artifacts", "run_events", "graph_segments")

        def blocked(proof):
            entered.set()
            if not release.wait(30):
                raise AssertionError("Original stopped worker release missing")
            return inspect(proof)

        with patch.object(inspector, "_inspect", side_effect=blocked):
            caller = asyncio.create_task(inspector.inspect(self.position))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 10))
                owner, = self.coordinator._runs[self.identity].reads
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                for _ in range(2):
                    owner.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(owner.done())
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                    await self.coordinator.inspect_compaction_result(self.position)
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                    self.coordinator.capture_idle()
            finally:
                release.set()
                await asyncio.gather(owner, caller, return_exceptions=True)
        self.assertTrue(owner.cancelled())
        self.assertEqual(self.rows(*before), before)
        checked = await inspector.inspect(self.position)
        self.assertEqual(checked.proof.position, self.position)
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_summary_is_not_role_replay_and_damaged_result_registration_faults(self):
        await self.prepare_summary()
        await self.to_summary_result()
        proof = await self.coordinator.inspect_compaction_result(self.position)
        with self.assertRaisesRegex(AdmissionDenied, "COMPACTION_ROLE_DECISION_FORBIDDEN"):
            self.gateway.decision_source(self.identity, proof.outcome)
        with patch.object(self.sources.replay, "acquire", side_effect=AssertionError("summary entered ordinary replay")):
            self.assertEqual(self.runtime._replays(self.identity, self.scheduler.clock()), ())
        original = self.attempt()
        damaged = loads(original["result"])
        damaged["response_ref"]["sha256"] = "0" * 64
        with self.db.transaction() as tx:
            trigger = tx.execute("SELECT sql FROM sqlite_master WHERE name='immutable_model_attempt_result'").fetchone()[0]
            tx.execute("DROP TRIGGER immutable_model_attempt_result")
            tx.execute("UPDATE model_attempts SET result=? WHERE id=?", (canonical_bytes(damaged).decode(), original["id"]))
            tx.commit()
        try:
            with self.assertRaisesRegex(StorageError, "COMPACTION_ATTEMPT_CORRUPT"):
                await StoppedCompactionExchange(self.coordinator, self.runtime).inspect(self.position)
            self.assertEqual(self.health.snapshot().status, "storage_fault")
            self.assertTrue(self.gateway._closed)
            self.assertTrue(self.coordinator._closed)
            self.assertEqual(len(self.requests), 1)
        finally:
            with self.db.transaction() as tx:
                tx.execute("UPDATE model_attempts SET result=? WHERE id=?", (original["result"], original["id"]))
                tx.execute(trigger)
                tx.commit()
