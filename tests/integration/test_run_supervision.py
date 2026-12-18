"""Actual background supervision, independent of graph progress or passive waiters."""

import asyncio
from dataclasses import asdict
from datetime import datetime
import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.pause import RunPauseService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.runtime.supervision import RunSupervisor
from tests.integration import test_active_budget_failure as failures
from tests.models import test_owned_graph_stop as streams


class SupervisorFixture(failures.ActiveBudgetFixture):
    async def watch(self):
        self.supervisor = RunSupervisor(self.activity, self.make_failure(), self.identity,
            flush_interval=0.02, drain_timeout=0.05)
        self.supervisor.start()
        self.addAsyncCleanup(self.supervisor.stop_and_drain)
        return self.supervisor

    async def until(self, predicate):
        async with asyncio.timeout(15):
            while not predicate():
                if self.supervisor._task.done():
                    self.supervisor._task.result()
                    self.fail("Supervisor ended before the expected observation")
                await asyncio.sleep(0.01)


class RunSupervisionTests(SupervisorFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()

    async def test_periodic_flush_and_cancelled_passive_wait_do_not_stop_work(self):
        supervisor = await self.watch()
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(supervisor.wait(), 0.03)
        self.assertFalse(supervisor._task.done())
        self.assertNotIn(self.identity, self.gateway._stopped)
        self.at(4)
        await self.until(lambda: self.facts()["total_ns"] == 4_000_000_000)
        with self.db.snapshot() as connection:
            events = connection.execute("SELECT count(*) FROM run_events WHERE type='budget.updated'").fetchone()[0]
        await asyncio.sleep(0.06)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='budget.updated'").fetchone()[0], events)
        self.assertTrue(await supervisor.stop_and_drain())
        self.retained()

    async def test_background_exhaustion_finishes_without_another_graph_dispatch(self):
        original = self.position
        supervisor = await self.watch()
        self.at(600)
        await asyncio.wait_for(supervisor.wait(), 15)
        self.assertEqual(self.service.get(self.run["id"])["status"], "failed")
        self.assertEqual(self.position, original)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)

    async def test_paused_idle_is_excluded_but_fixed_deadline_still_wakes(self):
        self.at(4)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        await RunPauseService(self.scheduler, coordinator=self.coordinator, models=self.gateway,
            tools=self.tool_gateway).confirm_pause(self.identity, expected_pause_generation=1)
        supervisor = await self.watch()
        self.at(900)
        await asyncio.sleep(0.06)
        self.assertEqual(self.facts()["active_seconds"], 4)
        self.assertEqual(self.service.get(self.run["id"])["pause_status"], "paused")
        with self.db.snapshot() as connection:
            deadline = connection.execute("SELECT deadline_at FROM run_configurations").fetchone()[0]
        self.scheduler.clock = lambda: datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        await asyncio.wait_for(supervisor.wait(), 15)
        self.assertEqual(self.facts()["active_seconds"], 4)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT stop_reason FROM runs").fetchone()[0], "RUN_DEADLINE_EXCEEDED")

    async def test_duplicate_supervisor_refuses_and_missing_original_clock_stops(self):
        supervisor = await self.watch()
        duplicate = RunSupervisor(self.activity, self.make_failure(), self.identity)
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_SUPERVISOR_CONFLICT"):
            duplicate.start()
        self.activity.ledger = RunActiveTime(self.scheduler, monotonic_ns=lambda: 9_999_000_000_000)
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_OWNER_LOST"):
            await asyncio.wait_for(supervisor.wait(), 5)
        self.assertIn(self.identity, self.gateway._stopped)
        self.activity.ledger = self.timer
        self.assertEqual(self.facts()["total_ns"], 0)
        self.retained()

    async def test_periodic_storage_fault_stops_original_owners_and_preserves_claim(self):
        supervisor = await self.watch()
        with patch.object(self.db, "transaction", side_effect=sqlite3.OperationalError("periodic storage fault")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "periodic storage fault"):
                await asyncio.wait_for(supervisor.wait(), 5)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertIn(self.identity, self.gateway._stopped)
        self.assertIn(self.identity, self.tool_gateway._stopped)
        self.retained()


class PreDispatchRunSupervisionTests(SupervisorFixture, unittest.IsolatedAsyncioTestCase):
    async def test_idle_watch_does_not_start_clock_and_real_reservation_wakes_it(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "agent_checkpoints.sqlite3"))
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory, human=self.human, inputs=self.runtime.inputs)
        self.activity = RunActivityService(self.scheduler, self.timer, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway)
        await self.watch()
        self.at(1000)
        await asyncio.sleep(0.06)
        self.assertIsNone(self.facts()["interval"])
        with self.db.snapshot() as connection:
            trigger = connection.execute("SELECT trigger_message_id FROM run_inputs").fetchone()[0]
        self.position = await self.coordinator.start(self.identity, self.segment(), {"identity": asdict(self.identity),
            "trigger_ref": trigger, "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        self.at(1003)
        await self.until(lambda: self.facts()["active_seconds"] == 3)


class StreamingRunSupervisionTests(SupervisorFixture, unittest.IsolatedAsyncioTestCase):
    streaming = True
    http_transport = streams.OwnedGraphStopContract.http_transport
    response = streams.OwnedGraphStopContract.response
    start_stream = streams.OwnedGraphStopContract.start_stream

    def setUp(self):
        SupervisorFixture.setUp(self)
        self.delay_close, self.wire = True, None

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_automatic_inflight_exhaustion_keeps_clock_and_original_cleanup(self):
        _, task = await self.start_stream()
        supervisor = await self.watch()
        self.at(600)
        await asyncio.wait_for(self.wire.closing.wait(), 10)
        self.retained()
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(supervisor.wait(), 0.03)
        self.at(604)
        await self.until(lambda: self.facts()["active_seconds"] == 604)
        self.retained()
        self.assertFalse(self.wire.closed)
        self.wire.close_release.set()
        await asyncio.wait_for(supervisor.wait(), 15)
        await task
        self.assertEqual(self.service.get(self.run["id"])["status"], "failed")
        self.assertEqual((self.facts()["active_seconds"], len(self.requests), self.transports[0].close_count), (604, 1, 1))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM role_candidates").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)

    async def test_teardown_wait_cancellation_retains_original_cleanup_without_terminal(self):
        _, task = await self.start_stream()
        supervisor = await self.watch()
        cleanup = asyncio.create_task(supervisor.stop_and_drain(timeout=2))
        await asyncio.wait_for(self.wire.closing.wait(), 5)
        cleanup.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await cleanup
        self.assertIsNotNone(supervisor._cleanup)
        self.assertFalse(supervisor._cleanup.done())
        self.retained()
        self.wire.close_release.set()
        self.assertTrue(await supervisor.stop_and_drain(timeout=2))
        await task
        self.retained()
        self.assertEqual(self.transports[0].close_count, 1)

    async def test_teardown_storage_fault_broadcasts_before_delayed_sdk_cleanup(self):
        _, task = await self.start_stream()
        supervisor = await self.watch()
        other = GraphCoordinator(self.scheduler, self.driver_factory)

        async def storage_fault(identity, timeout):
            await self.wire.closing.wait()
            with self.db.snapshot() as connection:
                connection.execute("SELECT * FROM missing_supervisor_drain_table").fetchall()

        with patch.object(self.tool_gateway, "drain_run", side_effect=storage_fault):
            with self.assertRaisesRegex(sqlite3.OperationalError, "missing_supervisor_drain_table"):
                await asyncio.wait_for(supervisor.stop_and_drain(timeout=5), 2)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(other._closed)
        self.assertFalse(self.wire.closed)
        self.assertFalse(task.done())
        self.retained()
        self.wire.close_release.set()
        self.assertTrue(await supervisor.stop_and_drain(timeout=5))
        await task
        self.assertEqual(self.transports[0].close_count, 1)
        self.retained()

