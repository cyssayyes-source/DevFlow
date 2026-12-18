"""Original monotonic exhaustion becomes failed only after actual owner cleanup."""

import asyncio
import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.failure import RunFailureService
from devflow.runtime.pause import RunPauseService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from tests.integration import test_active_time_boundaries as boundaries
from tests.models import test_owned_graph_stop as streams
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class ActiveBudgetFixture(AgentRuntimeFixture):
    setUp = boundaries.ActiveTimeBoundaryTests.setUp
    open_graph = boundaries.ActiveTimeBoundaryTests.open_graph
    at = boundaries.ActiveTimeBoundaryTests.at
    facts = boundaries.ActiveTimeBoundaryTests.facts

    def make_failure(self):
        return RunFailureService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("active-failure-v1", 1))

    def retained(self):
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
            self.assertIsNone(connection.execute("SELECT result_message_id FROM runs").fetchone()[0])


class ActiveBudgetFailureTests(ActiveBudgetFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        self.failure = self.make_failure()

    async def test_before_and_exact_limit_original_proof_replays_without_clock(self):
        original = self.facts()
        self.at(599)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_ACTIVE_TIME_NOT_DUE"):
            self.failure.request_active_failure(self.identity)
        self.assertEqual(self.facts(), original)
        self.assertNotIn(self.identity, self.gateway._stopped)
        self.at(600)
        intent = self.failure.request_active_failure(self.identity)
        self.assertEqual(intent["origin"]["total_ns"], 600_000_000_000)
        with patch.object(self.timer, "_clock", side_effect=AssertionError("Receipt cannot reset measurement")):
            self.assertEqual(self.make_failure().request_active_failure(self.identity), intent)
        self.at(604)
        result = await self.failure.settle_failure(self.identity)
        self.assertEqual((result["status"], self.facts()["active_seconds"]), ("failed", 604))
        self.assertEqual(self.facts()["interval"]["close_reason"], "terminal")
        with patch.object(self.timer, "_clock", side_effect=AssertionError("Terminal receipt cannot charge again")):
            self.assertEqual(self.make_failure().request_active_failure(self.identity), intent)
            self.assertEqual(await self.failure.settle_failure(self.identity), result)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
            self.assertIsNone(connection.execute("SELECT cancel_requested_at FROM runs").fetchone()[0])

    async def test_confirmed_idle_and_continue_only_do_not_exhaust(self):
        self.at(5)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        await RunPauseService(self.scheduler, coordinator=self.coordinator, models=self.gateway,
            tools=self.tool_gateway).confirm_pause(self.identity, expected_pause_generation=1)
        self.at(900)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_ACTIVE_TIME_NOT_DUE"):
            self.failure.request_active_failure(self.identity)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1, "continue", "continue"))
        with self.assertRaisesRegex(AdmissionDenied, "RUN_ACTIVE_TIME_NOT_DUE"):
            self.failure.request_active_failure(self.identity)
        self.assertEqual(self.facts()["active_seconds"], 5)
        self.assertNotIn(self.identity, self.gateway._stopped)

    async def test_reconstructed_timer_cannot_invent_exhaustion(self):
        self.at(601)
        self.activity.ledger = RunActiveTime(self.scheduler, monotonic_ns=lambda: 9_999_000_000_000)
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_OWNER_LOST"):
            self.failure.request_active_failure(self.identity)
        self.activity.ledger = self.timer
        self.retained()
        self.assertEqual(self.failure.request_active_failure(self.identity)["origin"]["total_ns"], 601_000_000_000)

    async def test_intent_failure_rolls_back_time_but_stops_original_work(self):
        self.at(600)
        before = self.facts()
        with patch.object(SqliteUnitOfWork, "store_receipt", side_effect=sqlite3.OperationalError("intent fault")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "intent fault"):
                self.failure.request_active_failure(self.identity)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertIn(self.identity, self.gateway._stopped)
        self.retained()
        self.at(603)
        self.assertEqual(self.failure.request_active_failure(self.identity)["origin"]["total_ns"], 603_000_000_000)
        await self.failure.settle_failure(self.identity)

    async def test_terminal_rollback_retains_claim_and_original_cause(self):
        self.at(600)
        intent = self.failure.request_active_failure(self.identity)
        original = self.failure.messages.create

        def fail_after_write(tx, message):
            original(tx, message)
            raise sqlite3.OperationalError("terminal fault")

        with patch.object(self.failure.messages, "create", side_effect=fail_after_write):
            with self.assertRaisesRegex(sqlite3.OperationalError, "terminal fault"):
                await self.failure.settle_failure(self.identity)
        self.retained()
        closed = self.facts()
        self.at(900)
        self.assertEqual(self.failure.request_active_failure(self.identity), intent)
        result = await self.failure.settle_failure(self.identity)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.facts(), closed)

    async def test_cancellation_takes_priority_after_exhaustion_intent(self):
        self.at(600)
        self.failure.request_active_failure(self.identity)
        cancel = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("cancel-v1", 1))
        command = cancel.request_cancel(self.identity, expected_run_version=self.service.get(self.run["id"])["version"],
            idempotency_key="cancel-after-active")
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_INTENT_REQUIRED"):
            await self.failure.settle_failure(self.identity)
        self.assertEqual((await cancel.settle_cancel(self.identity, command_id=command["command_id"]))["status"], "cancelled")


class ActiveBudgetStreamingTests(ActiveBudgetFixture, unittest.IsolatedAsyncioTestCase):
    streaming = True
    http_transport = streams.OwnedGraphStopContract.http_transport
    response = streams.OwnedGraphStopContract.response
    start_stream = streams.OwnedGraphStopContract.start_stream

    def setUp(self):
        ActiveBudgetFixture.setUp(self)
        self.delay_close, self.wire = True, None

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_exhaustion_waits_for_real_stream_close_and_bills_cleanup_tail(self):
        _, task = await self.start_stream()
        failure = self.make_failure()
        self.at(600)
        intent = failure.request_active_failure(self.identity)
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_DRAIN_UNVERIFIED"):
            await failure.settle_failure(self.identity, timeout=0.02)
        await asyncio.wait_for(self.wire.closing.wait(), 5)
        self.retained()
        self.assertFalse(self.wire.closed)
        self.at(606)
        self.wire.close_release.set()
        result = await failure.settle_failure(self.identity, timeout=10)
        await task
        self.assertEqual((result["status"], self.facts()["active_seconds"]), ("failed", 606))
        self.assertEqual(failure.request_active_failure(self.identity), intent)
        self.assertEqual((len(self.requests), self.transports[0].close_count), (1, 1))
        with self.db.snapshot() as connection:
            attempt = connection.execute("SELECT * FROM model_attempts").fetchone()
            self.assertIsNotNone(attempt["local_retirement_ref"])
            self.assertEqual(attempt["charged_tokens"], attempt["reserved_tokens"])
            self.assertEqual(connection.execute("SELECT count(*) FROM role_candidates").fetchone()[0], 0)

