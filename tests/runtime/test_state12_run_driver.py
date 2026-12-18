"""State12 publications and limits through the original retained RunDriver."""

import asyncio
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.compaction_fallback_documents import decode_compaction_fallback_document
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.model_dispatch import FallbackModelDispatch
from devflow.runtime.model_retry import ModelRetryService
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_fallback import (
    FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION, CompactionFallback,
)
from devflow.application.runs.control import PauseCommand
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_compaction_loop_failure as limit_support
from tests.runtime import test_compaction_run_driver as pump_support
from tests.runtime.test_fallback_execution import FallbackExecutionFixture
from tests.runtime.test_state12_successor import State12SuccessorFixture


class _State12PumpFixture(pump_support._PumpFixture):
    graph_version = FALLBACK_GRAPH_VERSION
    state_schema_version = FALLBACK_STATE_VERSION
    driver_factory = State12SuccessorFixture.driver_factory
    load_compaction_continuation = State12SuccessorFixture.load_compaction_continuation
    prepare_fallback_step = State12SuccessorFixture.prepare_fallback_step


class State12SuccessorPumpTests(_State12PumpFixture, unittest.IsolatedAsyncioTestCase):
    async def test_useful_publication_retains_worker_then_adopts_sends_and_cancels(self):
        await pump_support.CompactionRunDriverTests.test_ready_pause_then_original_pump_adopts_sends_and_cancels_once(self)
        self.assertEqual(self.rows("compaction_fallbacks")["compaction_fallbacks"], [])

    async def test_last_summary_slot_settles_original_successor_limit(self):
        await pump_support.CompactionRunDriverTests.test_last_summary_slot_retires_at_original_successor_limit(self)


class _FallbackPumpFixture(_State12PumpFixture):
    history_padding = ""
    reject_candidate = False
    allow_retry = False
    response = FallbackExecutionFixture.response
    fallback_checkpoint = FallbackExecutionFixture.fallback_checkpoint
    fallback_retry_checkpoint = FallbackExecutionFixture.fallback_retry_checkpoint

    def rebuild_runtime(self):
        super().rebuild_runtime()
        summary = self.dispatch
        fallback = FallbackModelDispatch(self.sources, scheduler=self.scheduler,
            artifacts_factory=self.artifacts, credentials_factory=self.credentials,
            http_transport_factory=self.http_transport)

        def dispatch(request):
            return summary if request["step"]["role"] == "compactor" else fallback

        self.gateway = ModelGateway(self.db, self.scheduler, self.store,
            lambda request: dispatch(request).factory(request), protocol=self.gateway_protocol,
            source_check=self.sources.source_check, tool_check=self.sources.tool_check,
            provider_check=lambda request, provider: dispatch(request).check(request, provider),
            checkpoint_check=self.checkpoint_check, compaction_checkpoint_check=self.compaction_checkpoint,
            fallback_checkpoint_check=self.fallback_checkpoint, clock=lambda: self.now, jitter=lambda: 0)
        self.runtime = AgentRuntimeService(self.scheduler, self.store, sources=self.sources,
            gateway=self.gateway, tools=self.tools)
        self.retries = ModelRetryService(self.gateway, self.sources,
            compaction_checkpoint_check=self.retry_checkpoint,
            fallback_checkpoint_check=self.fallback_retry_checkpoint)
        self.addAsyncCleanup(self.drain_gateway, self.gateway)

    async def prepare_summary(self):
        request = await super().prepare_summary()
        if self.reject_candidate:
            body = loads(self.summary_text)
            body["execution_observations"] = []
            self.summary_text = canonical_bytes(body).decode()
        return request

    def http_transport(self, spec):
        if getattr(self, "hold_fallback_close", False) and spec.document()["role"] != "compactor":
            self.close_entered, self.close_release = asyncio.Event(), asyncio.Event()
        return super().http_transport(spec)

    def assert_not_waiting_for_fixture_clock(self):
        if not self.allow_retry:
            super().assert_not_waiting_for_fixture_clock()

    async def pause_after_candidate(self, *args, **kwargs):
        position = await self.original_advance(*args, **kwargs)
        with self.db.snapshot() as connection:
            candidate = connection.execute("SELECT 1 FROM agent_decisions WHERE run_id=?",
                (self.identity.run_id,)).fetchone()
        if candidate is not None:
            self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, "pause_fallback_candidate", "pause"))
        return position

    async def cancel_original(self):
        command = self.pump.cancellation.request_cancel(self.identity,
            expected_run_version=self.run_row()["version"], idempotency_key="cancel_original_fallback")
        self.pump.notify()
        outcome = await self.outcome(60)
        self.assertEqual((outcome.status, outcome.reason), ("cancelled", None))
        self.assertTrue(command)
        self.assertEqual(self.rows("workspace_claims")["workspace_claims"], [])
        with self.db.snapshot() as connection:
            events = connection.execute("SELECT payload FROM run_events WHERE run_id=? AND type='run.finished'",
                (self.identity.run_id,)).fetchall()
        self.assertEqual(len(events), 1)
        self.assertEqual(loads(events[0][0])["validation_status"], "not_run")
        before = self.rows("runs", "run_events", "model_attempts", "model_retirements", "budget_accounts")
        self.assertEqual(await self.pump.wait(), outcome)
        self.assertEqual(self.rows(*before), before)


class State12FallbackPumpTests(_FallbackPumpFixture, unittest.IsolatedAsyncioTestCase):
    async def test_source_change_is_refused_without_registering_fallback(self):
        self.pause_ready = True
        self.start_pump()
        await self.until(lambda: self.pump.phase == "paused" and self.run_row()["pause_status"] == "paused")
        with self.db.transaction() as tx:
            self.sources.invalidate(tx, run_id=self.identity.run_id, source_id="loop_trigger",
                expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.now)
            tx.commit()
        self.scheduler.set_pause(PauseCommand(self.identity.run_id, 1, "continue_stale", "continue"))
        self.pump.notify()
        outcome = await self.outcome(60)
        self.assertEqual((outcome.status, outcome.reason), ("refused", "CONTEXT_SOURCE_INVALIDATED"))
        self.assertEqual(outcome.position.next_nodes, ("compaction_ready",))
        self.assertEqual(self.rows("compaction_ready", "compaction_fallbacks", "compaction_candidate_fallbacks"),
            {"compaction_ready": [], "compaction_fallbacks": [], "compaction_candidate_fallbacks": []})
        self.assertEqual([role for role, _ in self.requests], ["compactor"])
        self.assertTrue(self.rows("workspace_claims")["workspace_claims"])
        self.assertEqual(self.health.snapshot().status, "healthy")

    async def test_no_benefit_retry_is_passive_until_due_then_uses_original_input(self):
        self.retry_fallback, self.allow_retry = True, True
        self.original_advance = self.coordinator.advance
        with patch.object(self.coordinator, "advance", side_effect=self.pause_after_candidate):
            self.start_pump()
            original_task = self.pump._task
            await self.until(lambda: self.pump.phase == "retry_wait")
            original = self.rows("model_steps", "model_attempts", "compaction_fallbacks", "budget_accounts")
            checkpoints = await self.checkpoint_rows()
            polled = 0
            should_advance = self.retries.should_advance

            def poll(*args):
                nonlocal polled
                polled += 1
                return should_advance(*args)

            with patch.object(self.retries, "should_advance", side_effect=poll):
                self.pump.notify()
                await self.until(lambda: polled >= 2)
            self.assertEqual(self.rows(*original), original)
            self.assertEqual(await self.checkpoint_rows(), checkpoints)
            self.assertEqual([role for role, _ in self.requests], ["compactor", "planner"])
            with self.db.snapshot() as connection:
                retry = connection.execute("SELECT retry_at FROM model_attempts WHERE run_id=? AND retry_at IS NOT NULL",
                    (self.identity.run_id,)).fetchone()
            self.now = datetime.fromisoformat(retry["retry_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
            self.pump.notify()
            await self.until(lambda: self.pump.phase == "paused" and self.run_row()["pause_status"] == "paused")
        self.assertIs(self.pump._task, original_task)
        root = await self.driver.graph.aget_state(self.driver.config)
        self.assertEqual(root.values["compaction_continuation_kind"], "fallback")
        self.assertIsNone(root.values["compaction_successor"])
        fallback = decode_compaction_fallback_document(canonical_bytes(root.values["compaction_fallback"]),
                                                       expected_type=CompactionFallback)
        with self.db.snapshot() as connection:
            step = connection.execute("SELECT * FROM model_steps WHERE run_id=? AND role='planner'",
                (self.identity.run_id,)).fetchone()
        self.assertEqual((step["request_id"], step["input_artifact_id"]),
            (fallback.result.request.original_request.request_id, fallback.original_input_ref.artifact_id))
        self.assertEqual(self.rows("compaction_successors", "compaction_adoptions"),
                         {"compaction_successors": [], "compaction_adoptions": []})
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner", "planner"])
        self.assertEqual([item.closes for item in self.transports], [1, 1, 1])
        await self.cancel_original()

    async def test_candidate_rejection_keeps_original_close_owned_until_cancel_settles(self):
        self.reject_candidate, self.hold_fallback_close = True, True
        self.start_pump()
        original_task = self.pump._task
        try:
            await self.until(lambda: getattr(self, "close_entered", None) is not None and self.close_entered.is_set())
            self.assertEqual(len(self.rows("compaction_candidate_fallbacks")["compaction_candidate_fallbacks"]), 1)
            self.assertEqual(self.rows("compaction_ready", "compaction_successors", "compaction_adoptions"),
                {"compaction_ready": [], "compaction_successors": [], "compaction_adoptions": []})
            passive = asyncio.create_task(self.pump.wait())
            await asyncio.sleep(0)
            passive.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await passive
            self.pump.cancellation.request_cancel(self.identity,
                expected_run_version=self.run_row()["version"], idempotency_key="cancel_original_fallback")
            self.pump.notify()
            self.assertFalse(await self.gateway.drain(timeout=0.05))
            self.assertFalse(original_task.done())
            self.assertFalse(self.pump._turn_task.done())
            with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_RUN_DRIVER_BUSY"):
                self.pump.capture_idle()
            self.assertTrue(self.rows("workspace_claims")["workspace_claims"])
        finally:
            if getattr(self, "close_release", None) is not None:
                self.close_release.set()
        outcome = await self.outcome(60)
        self.assertEqual((outcome.status, outcome.reason), ("cancelled", None))
        self.assertEqual(self.rows("workspace_claims")["workspace_claims"], [])
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner"])
        self.assertEqual([item.closes for item in self.transports], [1, 1])
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)

    async def test_last_summary_slot_settles_fallback_limit_without_ordinary_attempt(self):
        self.final_summary = True
        self.start_pump()
        outcome = await self.outcome(180)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        self.assertEqual(outcome.position.next_nodes, ("fallback_limit",))
        self.assertEqual(len(self.rows("compaction_fallbacks")["compaction_fallbacks"]), 1)
        self.assertEqual(self.rows("compaction_adoptions")["compaction_adoptions"], [])
        self.assertEqual([role for role, _ in self.requests], ["compactor"])
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(self.rows("workspace_claims")["workspace_claims"], [])
        events = self.rows("run_events")["run_events"]
        with self.db.snapshot() as connection:
            finished = connection.execute("SELECT payload FROM run_events WHERE run_id=? AND type='run.finished'",
                (self.identity.run_id,)).fetchall()
        self.assertEqual(len(finished), 1)
        self.assertEqual(loads(finished[0][0])["validation_status"], "not_run")
        self.assertEqual(await self.pump.wait(), outcome)
        self.assertEqual(self.rows("run_events")["run_events"], events)


class State12CompactorLimitTests(limit_support._LimitFixture, State12SuccessorFixture,
                               unittest.IsolatedAsyncioTestCase):
    async def test_compactor_limit_retains_original_drain_then_settles_once(self):
        await limit_support.CompactionLoopFailureTests.test_original_compactor_limit_retains_cancelled_waiter_and_settles_once(self)

    async def test_damaged_limit_receipt_faults_without_releasing_claim(self):
        await limit_support.CompactionLoopFailureTests.test_corrupt_original_limit_receipt_faults_without_terminal_or_claim_release(self)


if __name__ == "__main__":
    unittest.main()
