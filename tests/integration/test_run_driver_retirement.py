"""Original loop cancellation must not erase retained turns or their faults."""

import asyncio
import os
import sqlite3
import unittest
from unittest.mock import patch

from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from tests.integration import test_run_driver_boundaries as boundary_tests
from tests.runtime import test_agent_runtime as agent_fixture


@unittest.skipUnless(os.name == "nt", "Uses the actual profiled Windows workspace fixture")
class RunDriverRetirementTests(agent_fixture.AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    setUp = boundary_tests.RunDriverBoundaryTests.setUp
    run_service = boundary_tests.RunDriverBoundaryTests.run_service
    rows = boundary_tests.RunDriverBoundaryTests.rows
    facts = boundary_tests.RunDriverBoundaryTests.facts
    driver_factory = boundary_tests.RunDriverBoundaryTests.driver_factory
    http_transport = boundary_tests.RunDriverBoundaryTests.http_transport
    response = boundary_tests.RunDriverBoundaryTests.response
    checkpoints = boundary_tests.RunDriverBoundaryTests.checkpoints
    until = boundary_tests.RunDriverBoundaryTests.until

    async def asyncSetUp(self):
        self.release_turn = asyncio.Event()
        self.source_error = None
        await boundary_tests.RunDriverBoundaryTests.asyncSetUp(self)
        self.addCleanup(self.release_turn.set)

    async def drain_pump(self):
        self.release_turn.set()
        try:
            if self.pump._task is not None:
                if self.source_error is None:
                    self.assertTrue(await self.pump.stop_and_drain(timeout=10))
                else:
                    with self.assertRaises(sqlite3.OperationalError) as caught:
                        await self.pump.stop_and_drain(timeout=10)
                    self.assertIs(caught.exception, self.source_error)
        finally:
            for driver in self.graph_drivers:
                proof = await driver.stop_and_drain(timeout=5)
                self.assertTrue(proof.driver_stopped and proof.writers_stopped)
            self.assertTrue(await self.coordinator.drain_cleanup())

    def start_paused(self):
        self.pump.start()
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
            idempotency_key="retirement-pause", action="pause"))

    async def cancel_original_loop(self):
        original = self.pump._task
        self.assertIsNotNone(original)
        original.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await self.pump.wait()
        self.assertIs(self.pump._task, original)
        self.assertTrue(original.cancelled())

    def assert_retained_without_execution(self):
        self.assertEqual(self.requests, [])
        self.assertEqual(self.credential_reads, [])
        self.assertEqual(self.transports, [])
        for table in ("graph_segments", "model_steps", "model_attempts", "tool_calls"):
            self.assertEqual(self.rows(table), [], table)
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        run = self.service.get(self.run["id"])
        self.assertEqual((run["status"], run["pause_status"]), ("running", "paused"))
        self.assertIsNone(run.get("result_message_id"))
        self.assertFalse(any(row["type"] == "run.finished" for row in self.rows("run_events")))

    async def test_cancelled_paused_loop_retires_repeatedly_without_replacing_cancelled_outcome(self):
        self.start_paused()
        await self.until(lambda: self.service.get(self.run["id"])["pause_status"] == "paused"
            and self.pump._turn_task is None)
        self.assert_retained_without_execution()
        original = self.facts()
        await self.cancel_original_loop()
        self.assertTrue(await self.pump.stop_and_drain(timeout=5))
        self.assertTrue(await self.pump.stop_and_drain(timeout=5))
        with self.assertRaises(asyncio.CancelledError):
            await self.pump.wait()
        self.assertTrue(self.pump.supervisor._task.done())
        self.assertEqual(self.facts(), original)
        self.assertEqual(self.scheduler.health.snapshot().status, "healthy")
        self.assert_retained_without_execution()

    async def test_cancelled_loop_cannot_retire_before_original_shielded_turn_finishes(self):
        entered = asyncio.Event()
        original_step = self.pump._step

        async def retained_step():
            result = await original_step()
            entered.set()
            await self.release_turn.wait()
            return result

        with patch.object(self.pump, "_step", retained_step):
            self.start_paused()
            await asyncio.wait_for(entered.wait(), 30)
            turn = self.pump._turn_task
            self.assertIsNotNone(turn)
            self.assertFalse(turn.done())
            self.assert_retained_without_execution()
            await self.cancel_original_loop()
            self.assertFalse(await self.pump.stop_and_drain(timeout=0.03))
            self.assertIs(self.pump._turn_task, turn)
            self.assertFalse(turn.done())
            self.assertFalse(turn.cancelled())
            self.assertTrue(self.pump.supervisor._task.done())
            self.assert_retained_without_execution()
            self.release_turn.set()
            self.assertTrue(await self.pump.stop_and_drain(timeout=5))
            self.assertFalse(turn.result())
        self.assertTrue(await self.pump.stop_and_drain(timeout=5))
        with self.assertRaises(asyncio.CancelledError):
            await self.pump.wait()
        self.assert_retained_without_execution()

    async def test_late_source_fault_in_admission_handler_stops_shared_owners_and_survives_drain(self):
        entered = asyncio.Event()
        original_step = self.pump._step
        original_state = self.pump._state
        other_coordinator = GraphCoordinator(self.scheduler, self.driver_factory)

        async def refused_step():
            await original_step()
            entered.set()
            await self.release_turn.wait()
            raise AdmissionDenied("RETIREMENT_TEST_RECHECK")

        def read_missing_source():
            original_state()
            try:
                with self.db.snapshot() as connection:
                    connection.execute("SELECT * FROM missing_run_driver_retirement_source").fetchall()
            except sqlite3.OperationalError as error:
                self.source_error = error
                raise

        with patch.object(self.pump, "_step", refused_step):
            self.start_paused()
            await asyncio.wait_for(entered.wait(), 30)
            turn = self.pump._turn_task
            self.assertFalse(turn.done())
            self.assert_retained_without_execution()
            before = self.scheduler.health.snapshot()
            await self.cancel_original_loop()
            self.assertEqual(self.scheduler.health.snapshot(), before)
            self.assertFalse(other_coordinator._closed)
            with patch.object(self.pump, "_state", read_missing_source):
                self.release_turn.set()
                with self.assertRaisesRegex(sqlite3.OperationalError, "missing_run_driver_retirement_source") as caught:
                    await asyncio.wait_for(asyncio.shield(turn), 5)
                self.assertIs(caught.exception, self.source_error)
        after = self.scheduler.health.snapshot()
        self.assertEqual((after.status, after.reason_code), ("storage_fault", "RUN_DRIVER_STORAGE_UNAVAILABLE"))
        self.assertEqual(after.revision, before.revision + 1)
        self.assertTrue(other_coordinator._closed)
        self.assertTrue(self.coordinator._closed)
        self.assertTrue(self.gateway._closed)
        self.assertTrue(self.tool_gateway._closed)
        for _ in range(2):
            with self.assertRaises(sqlite3.OperationalError) as caught:
                await self.pump.stop_and_drain(timeout=5)
            self.assertIs(caught.exception, self.source_error)
            with self.assertRaises(asyncio.CancelledError):
                await self.pump.wait()
        self.assertEqual(self.scheduler.health.snapshot(), after)
        self.assertTrue(self.pump.supervisor._task.done())
        self.assertFalse(turn.cancelled())
        self.assert_retained_without_execution()

    async def test_source_fault_completed_with_loop_cancellation_remains_available_to_drain(self):
        original_step = self.pump._step
        completed_turns = []

        async def fault_as_loop_is_cancelled():
            await original_step()
            completed_turns.append(self.pump._turn_task)
            self.pump._task.cancel()
            try:
                with self.db.snapshot() as connection:
                    connection.execute("SELECT * FROM missing_simultaneous_driver_source").fetchall()
            except sqlite3.OperationalError as error:
                self.source_error = error
                raise

        with patch.object(self.pump, "_step", fault_as_loop_is_cancelled):
            self.start_paused()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(self.pump.wait(), 30)
        self.assertEqual(len(completed_turns), 1)
        self.assertIs(completed_turns[0].exception(), self.source_error)
        self.assertEqual(self.scheduler.health.snapshot().status, "storage_fault")
        for _ in range(2):
            with self.assertRaises(sqlite3.OperationalError) as caught:
                await self.pump.stop_and_drain(timeout=5)
            self.assertIs(caught.exception, self.source_error)
        self.assert_retained_without_execution()


if __name__ == "__main__":
    unittest.main()
