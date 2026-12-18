"""Immutable Run deadlines settle only after the original execution owners stop."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import sqlite3
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from contracts.validation import loads
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.failure import RunFailureService
from devflow.runtime.pause import RunPauseService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from devflow.runtime.scheduler import _stamp
from tests.integration.test_graph_retirement import checkpoint_counts
from tests.models.streaming_fixtures import WireStream, event
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class RunDeadlineTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_agent()
        with self.db.snapshot() as connection:
            self.deadline_text = connection.execute("SELECT deadline_at FROM run_configurations WHERE run_id=?",
                (self.identity.run_id,)).fetchone()[0]
        self.deadline = datetime.fromisoformat(self.deadline_text.replace("Z", "+00:00"))

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        self.failure = self.make_failure()

    def make_failure(self, coordinator=None):
        return RunFailureService(self.scheduler, self.store, coordinator=coordinator or self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("deadline-v1", 1))

    def due(self):
        self.scheduler.clock = lambda: self.deadline
        return self.failure.request_deadline_failure(self.identity)

    def cancellation(self):
        return RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("cancel-v1", 1))

    def cancel(self, cancellation, key):
        return cancellation.request_cancel(self.identity,
            expected_run_version=self.service.get(self.run["id"])["version"], idempotency_key=key)

    def counts(self):
        with self.db.snapshot() as connection:
            return tuple(connection.execute("SELECT (SELECT count(*) FROM messages),"
                "(SELECT count(*) FROM run_events),(SELECT count(*) FROM artifacts),"
                "(SELECT count(*) FROM command_receipts)").fetchone())

    def assert_retained(self):
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT * FROM runs WHERE id=?", (self.run["id"],)).fetchone()
            self.assertIsNone(run["result_message_id"])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)

    async def test_not_due_and_naive_clock_do_not_record_intent_or_close_owners(self):
        before = self.counts()
        self.scheduler.clock = lambda: self.deadline - timedelta(microseconds=1)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_DEADLINE_NOT_DUE"):
            self.failure.request_deadline_failure(self.identity)
        self.scheduler.clock = lambda: self.deadline.replace(tzinfo=None)
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            self.failure.request_deadline_failure(self.identity)
        self.assertEqual(self.counts(), before)
        self.assertFalse(self.coordinator._runs[self.identity].closed)
        self.assertNotIn(self.identity, self.gateway._stopped)
        self.assertNotIn(self.identity, self.tool_gateway._stopped)
        self.assertEqual(self.service.get(self.run["id"])["status"], "running")

    async def test_deadline_boundary_exact_replay_and_atomic_failed_result(self):
        writes = await checkpoint_counts(self.saver)
        self.scheduler.clock = lambda: self.deadline.astimezone(timezone(timedelta(hours=8)))
        intent = self.failure.request_deadline_failure(self.identity)
        self.assertEqual(intent["origin"], {"error_code": "RUN_DEADLINE_EXCEEDED",
            "deadline_at": self.deadline_text, "observed_at": _stamp(self.deadline)})
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT * FROM runs WHERE id=?", (self.run["id"],)).fetchone()
            self.assertEqual((run["status"], run["stop_reason"], run["cancel_requested_at"]),
                ("recovering", "RUN_DEADLINE_EXCEEDED", None))
        counts = self.counts()
        self.scheduler.clock = lambda: self.deadline - timedelta(days=1)
        self.assertEqual(self.failure.request_deadline_failure(self.identity), intent)
        self.scheduler.clock = lambda: self.deadline + timedelta(days=1)
        self.assertEqual(self.make_failure().request_deadline_failure(self.identity), intent)
        self.assertEqual(self.counts(), counts)
        with patch.object(self.coordinator, "_factory", side_effect=AssertionError("no new driver")):
            result = await self.failure.settle_failure(self.identity)
        self.assertEqual(result["status"], "failed")
        record = SqliteArtifactRegistry(self.db).get_artifact(result["evidence_ref"])
        evidence = loads(self.store.read_internal(record.reference, run_id=self.run["id"]))
        self.assertEqual(evidence["origin"], intent["origin"])
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT * FROM runs WHERE id=?", (self.run["id"],)).fetchone()
            self.assertEqual((run["status"], run["stop_reason"], run["cancel_requested_at"]),
                ("failed", "RUN_DEADLINE_EXCEEDED", None))
            self.assertEqual(run["result_message_id"], result["result_message_id"])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM messages WHERE usage_class='run_result'").fetchone()[0], 1)
            events = connection.execute("SELECT payload FROM run_events WHERE type='run.finished'").fetchall()
            self.assertEqual(len(events), 1)
            self.assertEqual(loads(events[0][0])["validation_status"], "not_run")
            receipts = connection.execute("SELECT scope FROM command_receipts WHERE scope IN (?,?)",
                ("failure:" + self.run["id"], "failed:" + self.run["id"])).fetchall()
            self.assertEqual(len(receipts), 2)
        counts = self.counts()
        self.assertEqual(self.failure.request_deadline_failure(self.identity), intent)
        self.assertEqual(await self.make_failure().settle_failure(self.identity), result)
        self.assertEqual(self.counts(), counts)
        self.assertEqual(await checkpoint_counts(self.saver), writes)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))

    async def test_different_epoch_is_rejected_before_deadline_stop(self):
        self.scheduler.clock = lambda: self.deadline
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_IDENTITY_CONFLICT"):
            self.failure.request_deadline_failure(replace(self.identity, execution_epoch=self.identity.execution_epoch + 1))
        self.assertFalse(self.coordinator._runs[self.identity].closed)
        self.assert_retained()

    async def test_fresh_graph_owner_cannot_certify_historical_work(self):
        self.due()
        foreign = self.make_failure(GraphCoordinator(self.scheduler, self.driver_factory))
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_DRAIN_UNVERIFIED"):
            await foreign.settle_failure(self.identity, timeout=0.1)
        self.assert_retained()
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT status,stop_reason,recovery_reason FROM runs").fetchone()
            self.assertEqual(tuple(row), ("recovery_required", "RUN_DEADLINE_EXCEEDED", "FAILURE_DRAIN_UNVERIFIED"))
        self.assertEqual((await self.failure.settle_failure(self.identity))["status"], "failed")

    async def test_intent_write_failure_rolls_back_but_stops_actual_owners(self):
        self.scheduler.clock = lambda: self.deadline
        before = self.counts()
        with patch.object(SqliteUnitOfWork, "store_receipt", side_effect=sqlite3.OperationalError("intent storage fault")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "intent storage fault"):
                self.failure.request_deadline_failure(self.identity)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._runs[self.identity].closed)
        self.assertIn(self.identity, self.gateway._stopped)
        self.assertIn(self.identity, self.tool_gateway._stopped)
        self.assert_retained()
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT status,stop_reason,cancel_requested_at FROM runs").fetchone()
            self.assertEqual(tuple(row), ("running", None, None))
        self.due()
        self.assertEqual((await self.failure.settle_failure(self.identity))["status"], "failed")

    async def test_storage_unavailable_before_read_stops_original_owners(self):
        with patch.object(self.db, "transaction", side_effect=StorageError("unavailable")):
            with self.assertRaises(StorageError):
                self.failure.request_deadline_failure(self.identity)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._runs[self.identity].closed)
        self.assertIn(self.identity, self.gateway._stopped)
        self.assertIn(self.identity, self.tool_gateway._stopped)
        self.assert_retained()

    async def test_terminal_failure_preserves_inputs_claim_and_unique_retry(self):
        self.runtime.inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Retain deadline input"}, idempotency_key="deadline-input")
        self.due()
        writes = await checkpoint_counts(self.saver)
        with patch.object(self.failure.messages, "create", side_effect=sqlite3.OperationalError("terminal storage fault")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "terminal storage fault"):
                await self.failure.settle_failure(self.identity)
        self.assert_retained()
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM run_input_entries").fetchone()[0], "received")
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts WHERE scope=?",
                ("failed:" + self.run["id"],)).fetchone()[0], 0)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        result = await self.failure.settle_failure(self.identity)
        self.assertEqual(await self.failure.settle_failure(self.identity), result)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT status,not_applied_reason FROM run_input_entries").fetchone()
            self.assertEqual(tuple(row), ("not_applied", "RUN_FAILED"))
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts WHERE scope=?",
                ("failed:" + self.run["id"],)).fetchone()[0], 1)
        self.assertEqual(await checkpoint_counts(self.saver), writes)

    async def paused_question(self, answer):
        self.question_before_plan = True
        for _ in range(16):
            if self.position.kind == "human_wait":
                break
            await self.next_segment()
        else:
            self.fail("Real graph did not enter a question")
        binding = self.position.waits[0].binding
        if answer:
            question = self.human.get(self.identity, binding)
            self.human.answer(self.identity, binding, {"question_revision": binding.revision,
                "expected_question_version": question["version"], "disposition": "submitted",
                "values": {"target": "Retain original answer"}}, idempotency_key="answer")
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        pause = RunPauseService(self.scheduler, coordinator=self.coordinator, models=self.gateway, tools=self.tool_gateway)
        await pause.confirm_pause(self.identity, expected_pause_generation=1)
        writes, requests = await checkpoint_counts(self.saver), len(self.requests)
        with self.db.snapshot() as connection:
            question = dict(connection.execute("SELECT * FROM questions WHERE id=?", (binding.wait_id,)).fetchone())
            intents = [dict(row) for row in connection.execute("SELECT * FROM question_resume_intents")]
        self.due()
        with patch.object(self.coordinator, "resume", side_effect=AssertionError("deadline cannot resume")), \
                patch.object(self.coordinator, "_factory", side_effect=AssertionError("deadline cannot create driver")):
            await self.failure.settle_failure(self.identity)
        with self.db.snapshot() as connection:
            current = dict(connection.execute("SELECT * FROM questions WHERE id=?", (binding.wait_id,)).fetchone())
            self.assertEqual(current["status"], "answered" if answer else "withdrawn")
            for field in ("wait_position", "entry_dispatch_id", "answer_input_id", "settled"):
                self.assertEqual(current[field], question[field])
            self.assertEqual([dict(row) for row in connection.execute("SELECT * FROM question_resume_intents")], intents)
            run = connection.execute("SELECT status,pause_status,cancel_requested_at,blocking_question_id FROM runs").fetchone()
            self.assertEqual(tuple(run), ("failed", "paused", None, None))
            if answer:
                entry = connection.execute("SELECT status,not_applied_reason FROM run_input_entries WHERE id=?",
                    (question["answer_input_id"],)).fetchone()
                self.assertEqual(tuple(entry), ("not_applied", "RUN_FAILED"))
        self.assertEqual(await checkpoint_counts(self.saver), writes)
        self.assertEqual(len(self.requests), requests)

    async def test_paused_pending_question_withdraws_without_resume(self):
        await self.paused_question(False)

    async def test_paused_answered_question_keeps_original_unconsumed_answer(self):
        await self.paused_question(True)

    async def question_deadline_precedes_failure_intent(self, *, answer):
        self.question_before_plan = True
        for _ in range(16):
            if self.position.kind == "human_wait":
                break
            await self.next_segment()
        self.assertEqual(self.position.kind, "human_wait")
        binding = self.position.waits[0].binding
        question = self.human.get(self.identity, binding)
        writes = await checkpoint_counts(self.saver)
        requests = len(self.requests)
        self.scheduler.clock = lambda: self.deadline
        if answer:
            with self.assertRaisesRegex(AdmissionDenied, "RUN_DEADLINE_EXCEEDED"):
                self.human.answer(self.identity, binding, {"question_revision": binding.revision,
                    "expected_question_version": question["version"], "disposition": "submitted",
                    "values": {"target": "Too late"}}, idempotency_key="late-answer")
        else:
            self.human.reconcile_control(self.identity, binding)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT stop_reason FROM runs").fetchone()[0], "RUN_DEADLINE_EXCEEDED")
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts WHERE scope=?",
                ("failure:" + self.run["id"],)).fetchone()[0], 0)
        intent = self.failure.request_deadline_failure(self.identity)
        result = await self.failure.settle_failure(self.identity)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.failure.request_deadline_failure(self.identity), intent)
        self.assertEqual(await self.failure.settle_failure(self.identity), result)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT status FROM questions").fetchone()[0], "withdrawn")
            self.assertEqual(connection.execute("SELECT count(*) FROM run_input_entries").fetchone()[0], 0)
        self.assertEqual(await checkpoint_counts(self.saver), writes)
        self.assertEqual(len(self.requests), requests)

    async def test_late_answer_deadline_reason_is_adopted_by_failure_service(self):
        await self.question_deadline_precedes_failure_intent(answer=True)

    async def test_wait_reconciliation_deadline_reason_is_adopted_by_failure_service(self):
        await self.question_deadline_precedes_failure_intent(answer=False)

    async def test_cancel_wins_after_deadline_intent(self):
        self.due()
        cancellation = self.cancellation()
        self.cancel(cancellation, "cancel-deadline")
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_INTENT_REQUIRED"):
            await self.failure.settle_failure(self.identity)
        self.assert_retained()
        self.assertEqual((await cancellation.settle_cancel(self.identity, command_id="cancel-deadline"))["status"], "cancelled")

    async def test_late_cancel_wins_at_final_terminal_barrier(self):
        self.due()
        cancellation = self.cancellation()
        publish = self.store.publish_projection
        def cancel_before_terminal(*args, **kwargs):
            self.cancel(cancellation, "late-cancel")
            return publish(*args, **kwargs)
        with patch.object(self.store, "publish_projection", side_effect=cancel_before_terminal):
            with self.assertRaisesRegex(AdmissionDenied, "FAILURE_INTENT_REQUIRED"):
                await self.failure.settle_failure(self.identity)
        self.assert_retained()
        result = await cancellation.settle_cancel(self.identity, command_id="late-cancel")
        self.assertEqual(result["status"], "cancelled")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts WHERE scope=?",
                ("failed:" + self.run["id"],)).fetchone()[0], 0)

    async def test_unverified_original_drain_keeps_claim_and_deadline_reason(self):
        self.due()
        with patch.object(self.gateway, "drain_run", new=AsyncMock(return_value=False)):
            with self.assertRaisesRegex(AdmissionDenied, "FAILURE_DRAIN_UNVERIFIED"):
                await self.failure.settle_failure(self.identity)
        self.assert_retained()
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT status,stop_reason,cancel_requested_at FROM runs").fetchone()
            self.assertEqual(tuple(row), ("recovery_required", "RUN_DEADLINE_EXCEEDED", None))


class StreamingDeadlineTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    streaming = True

    def setUp(self):
        self.setup_agent()
        self.wire = None

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def response(self, spec, request):
        self.requests.append((spec.document()["role"], request))
        self.wire = WireStream([event({"type": "response.created", "sequence_number": 0,
            "response": {"id": "deadline_stream", "model": "offline", "status": "in_progress", "output": []}},
            "response.created")], entered=asyncio.Event(), release=asyncio.Event())
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=self.wire)

    async def test_deadline_retires_inflight_sdk_before_failed_commit(self):
        await self.prepare_first_request()
        active = asyncio.create_task(self.next_segment())
        try:
            async with asyncio.timeout(15):
                while self.wire is None:
                    if active.done():
                        active.result()
                    await asyncio.sleep(0.01)
                await self.wire.entered.wait()
            failure = RunFailureService(self.scheduler, self.store, coordinator=self.coordinator,
                models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("deadline-v1", 1))
            with self.db.snapshot() as connection:
                deadline = connection.execute("SELECT deadline_at FROM run_configurations").fetchone()[0]
            self.scheduler.clock = lambda: datetime.fromisoformat(deadline.replace("Z", "+00:00"))
            failure.request_deadline_failure(self.identity)
            result = await failure.settle_failure(self.identity, timeout=10)
            await active
            self.assertEqual(result["status"], "failed")
            self.assertTrue(self.wire.closed)
            self.assertEqual(len(self.requests), 1)
            with self.db.snapshot() as connection:
                attempt = connection.execute("SELECT * FROM model_attempts").fetchone()
                self.assertIsNotNone(attempt["local_retirement_ref"])
                self.assertGreater(attempt["charged_tokens"], 0)
                self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
                run = connection.execute("SELECT status,stop_reason,cancel_requested_at FROM runs").fetchone()
                self.assertEqual(tuple(run), ("failed", "RUN_DEADLINE_EXCEEDED", None))
                self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
                self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
        finally:
            self.gateway.signal_stop(self.identity)
            if self.wire is not None:
                self.wire.release.set()
            await asyncio.wait_for(asyncio.gather(active, return_exceptions=True), 15)


if __name__ == "__main__":
    unittest.main()
