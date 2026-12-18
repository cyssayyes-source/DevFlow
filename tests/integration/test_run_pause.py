"""Pause confirmation uses original quiescent owners without cancelling work."""

import asyncio
import os
import sqlite3
import unittest
from unittest.mock import AsyncMock, patch

from contracts.validation import loads
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.pause import RunPauseService
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from tests.models.test_facade_controls import FacadeControlContract
from tests.runtime.test_agent_runtime import AgentRuntimeFixture
from tests.integration.test_process_gateway import ProcessFixture


class PauseAssertions:
    def service_for(self, coordinator=None):
        return RunPauseService(self.scheduler, coordinator=coordinator or self.coordinator,
                               models=self.gateway, tools=self.tool_gateway)

    def request(self, generation=0, key="pause"):
        return self.scheduler.set_pause(PauseCommand(self.run["id"], generation, key, "pause"))

    def assert_paused(self, generation=1):
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT * FROM runs WHERE id=?", (self.run["id"],)).fetchone()
            self.assertEqual((run["pause_status"], run["pause_generation"]), ("paused", generation))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM pause_confirmations").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.paused'").fetchone()[0], 1)
        self.assertFalse(self.coordinator._runs[self.identity].closed)
        self.assertNotIn(self.identity, self.gateway._stopped)
        self.assertNotIn(self.identity, self.tool_gateway._stopped)


class RunPauseTests(PauseAssertions, AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_agent()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()

    async def test_boundary_confirms_once_same_generation_and_continue_retains_owners(self):
        requested = self.request()
        service = self.service_for()
        result = await service.confirm_pause(self.identity, expected_pause_generation=1)
        self.assertEqual((result["pause_generation"], result["run_version"]), (1, requested.run_version + 1))
        self.assert_paused()
        self.assertEqual(await self.service_for().confirm_pause(self.identity, expected_pause_generation=1), result)
        with self.db.snapshot() as connection:
            proof = loads(connection.execute("SELECT evidence FROM pause_confirmations").fetchone()[0])
            self.assertEqual(len(proof["graph"]["segments"]), 1)
            self.assertEqual(proof["models"]["attempts"], [])
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1, "continue", "continue"))
        with self.assertRaisesRegex(AdmissionDenied, "PAUSE_GENERATION_CONFLICT"):
            await service.confirm_pause(self.identity, expected_pause_generation=1)
        await self.next_segment()
        self.assertEqual(self.service.get(self.run["id"])["pause_status"], "active")

    async def test_fresh_owner_with_historical_checkpoint_cannot_confirm(self):
        self.request()
        foreign = GraphCoordinator(self.scheduler, lambda identity: self.fail("new driver cannot prove quiescence"))
        with self.assertRaisesRegex(AdmissionDenied, "PAUSE_QUIESCENCE_UNVERIFIED"):
            await self.service_for(foreign).confirm_pause(self.identity, expected_pause_generation=1)
        self.assertEqual(self.service.get(self.run["id"])["pause_status"], "requested")
        await self.service_for().confirm_pause(self.identity, expected_pause_generation=1)
        self.assert_paused()

    async def test_waiting_question_can_pause_and_answer_does_not_continue(self):
        self.question_before_plan = True
        for _ in range(16):
            if self.position.kind == "human_wait":
                break
            await self.next_segment()
        self.assertEqual(self.position.kind, "human_wait")
        self.request()
        await self.service_for().confirm_pause(self.identity, expected_pause_generation=1)
        self.assert_paused()
        binding = self.position.waits[0].binding
        question = self.human.get(self.identity, binding)
        self.human.answer(self.identity, binding, {"question_revision": binding.revision,
            "expected_question_version": question["version"], "disposition": "submitted", "values": {"target": "new target"}},
            idempotency_key="answer")
        self.assertEqual(self.service.get(self.run["id"])["pause_status"], "paused")
        intent = self.human.pending_intent(self.identity, binding)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            await self.coordinator.resume(self.position, self.segment(), intent)
        self.assertEqual(len(self.requests), 1)

    async def test_pause_transaction_failure_retains_requested_and_closes_health(self):
        self.request()
        def failed_event(tx, *args):
            self.assertEqual(tx.execute("SELECT count(*) FROM pause_confirmations").fetchone()[0], 1)
            tx.execute("SELECT * FROM missing_pause_commit")
        with patch("devflow.infrastructure.sqlite.repositories.run_control.append_run_event", side_effect=failed_event):
            with self.assertRaises(sqlite3.OperationalError):
                await self.service_for().confirm_pause(self.identity, expected_pause_generation=1)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT pause_status FROM runs").fetchone()[0], "requested")
            self.assertEqual(connection.execute("SELECT count(*) FROM pause_confirmations").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._runs[self.identity].closed)

    async def test_unknown_graph_refuses_pause_and_cancellation_rejects_new_manual_controls(self):
        with patch.object(self.runtime, "refresh_control", side_effect=RuntimeError("unknown graph boundary")):
            with self.assertRaisesRegex(RuntimeError, "unknown graph boundary"):
                await self.next_segment()
        original = self.request()
        with self.assertRaisesRegex(AdmissionDenied, "PAUSE_CONFIRMATION_NOT_READY"):
            await self.service_for().confirm_pause(self.identity, expected_pause_generation=1)
        cancellation = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("pause-stop-v1", 1))
        cancellation.request_cancel(self.identity, expected_run_version=self.service.get(self.run["id"])["version"],
                                    idempotency_key="cancel")
        for action in ("pause", "continue"):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_STOPPING"):
                self.scheduler.set_pause(PauseCommand(self.run["id"], 1, "new-" + action, action))
        self.assertEqual(self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause")), original)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM pause_confirmations").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.paused'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)


class StreamingPauseTests(PauseAssertions, FacadeControlContract, unittest.IsolatedAsyncioTestCase):
    async def test_first_storage_fault_immediately_stops_actual_request_without_waiting_for_pause_timeout(self):
        _, task = await self.start_request()
        self.request()
        passive_cancelled = asyncio.Event()

        async def passive_wait(*args):
            try:
                await asyncio.Event().wait()
            finally:
                passive_cancelled.set()

        with patch.object(self.coordinator, "wait_quiescent", side_effect=passive_wait), \
                patch.object(self.tool_gateway, "wait_quiescent", new=AsyncMock(side_effect=sqlite3.OperationalError("fault"))):
            with self.assertRaisesRegex(sqlite3.OperationalError, "fault"):
                await asyncio.wait_for(self.service_for().confirm_pause(
                    self.identity, expected_pause_generation=1, timeout=60), 2)
        self.assertTrue(passive_cancelled.is_set())
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertTrue(self.gateway._closed)
        self.assertTrue(self.tool_gateway._closed)
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 15)
        self.assertTrue(self.wire.closed)
        self.assertEqual([transport.close_count for transport in self.transports], [1])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM pause_confirmations").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
            self.assertIsNone(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
        self.health.finish_reconcile(self.health.begin_reconcile())
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
            await self.next_segment()

    async def test_wait_timeout_and_cancelled_waiter_leave_actual_request_running(self):
        prepared, task = await self.start_request()
        self.request()
        service = self.service_for()
        with self.assertRaisesRegex(AdmissionDenied, "PAUSE_QUIESCENCE_UNVERIFIED"):
            await service.confirm_pause(self.identity, expected_pause_generation=1, timeout=0.02)
        waiting = asyncio.create_task(service.confirm_pause(self.identity, expected_pause_generation=1, timeout=5))
        await asyncio.sleep(0.02)
        waiting.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiting
        self.assertFalse(task.done())
        self.assertFalse(self.wire.closed)
        self.assertNotIn(self.identity, self.gateway._stopped)
        self.wire.release.set()
        await task
        self.original_result(prepared, adopted=True)
        await service.confirm_pause(self.identity, expected_pause_generation=1)
        self.assert_paused()
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1, "continue", "continue"))
        await self.reach("dispatch_decision")
        self.assertEqual(len(self.requests), 1)

    async def test_old_confirmation_cannot_overwrite_continue_and_new_pause_generation(self):
        _, task = await self.start_request()
        self.request()
        service = self.service_for()
        waiting = asyncio.create_task(service.confirm_pause(self.identity, expected_pause_generation=1, timeout=5))
        await asyncio.sleep(0.02)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1, "continue", "continue"))
        self.request(2, "new-pause")
        self.wire.release.set()
        await task
        with self.assertRaisesRegex(AdmissionDenied, "PAUSE_GENERATION_CONFLICT"):
            await waiting
        self.assertEqual(self.service.get(self.run["id"])["pause_status"], "requested")
        await service.confirm_pause(self.identity, expected_pause_generation=3)
        self.assert_paused(3)


@unittest.skipUnless(os.name == "nt", "Actual Windows process preparation")
class PlannedProcessPauseTests(ProcessFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_process()

    async def test_unreserved_process_plan_is_kept_for_approval_without_start_or_disposal(self):
        prepared = self.prepare()
        self.gateway.plan(prepared)
        def forbidden(*args):
            raise AssertionError("Pause before any graph/model operation")
        coordinator = GraphCoordinator(self.scheduler, forbidden)
        models = ModelGateway(self.db, self.scheduler, self.store, forbidden,
                              source_check=forbidden, checkpoint_check=forbidden)
        pause = RunPauseService(self.scheduler, coordinator=coordinator, models=models, tools=self.gateway)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("pause cannot start")), \
                patch.object(self.journal.backend, "dispose", side_effect=AssertionError("pause retains preparation")):
            await pause.confirm_pause(self.identity, expected_pause_generation=1)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT status,reservation_id,result FROM tool_calls").fetchone()
            self.assertEqual(tuple(row), ("planned", None, None))
            self.assertEqual(connection.execute("SELECT count(*) FROM process_results").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        self.assertTrue(self.journal._prepared)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1, "continue", "continue"))
        self.assertNotIn(self.identity, self.gateway._stopped)
        self.journal.stage_approval(self.human, self.display, self.identity, "process", request_id="approval-after-continue")


if __name__ == "__main__":
    unittest.main()
