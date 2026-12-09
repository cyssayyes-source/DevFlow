"""The original watcher waits for a real local writer without blocking the loop."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import threading
import unittest
from unittest.mock import patch

from devflow.runtime.supervision import RunSupervisor
from tests.integration.test_run_supervision import SupervisorFixture


class SupervisorWriterTests(SupervisorFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()

    @asynccontextmanager
    async def local_writer(self):
        entered, release = threading.Event(), threading.Event()

        def write():
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET version=version WHERE id=?", (self.run["id"],))
                entered.set()
                if not release.wait(20):
                    raise AssertionError("Original writer was not released")
                tx.commit()

        worker = asyncio.create_task(asyncio.to_thread(write))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))
            yield
        finally:
            release.set()
            await worker

    async def test_original_watch_survives_writer_longer_than_sqlite_busy_bound(self):
        supervisor = await self.watch()
        async with self.local_writer():
            self.assertEqual(self.db.busy_timeout_ms, 5000)
            self.at(4)
            await asyncio.sleep(0.1)
            self.assertFalse(supervisor._task.done())
            self.assertEqual(self.health.snapshot().status, "healthy")
            await asyncio.sleep(5.1)
            self.assertFalse(supervisor._task.done())
            self.assertEqual(self.health.snapshot().status, "healthy")
        await self.until(lambda: self.facts()["total_ns"] == 4_000_000_000)
        self.assertNotIn(self.identity, self.gateway._stopped)
        self.retained()

    async def test_writer_wait_is_charged_before_original_active_failure(self):
        supervisor = await self.watch()
        self.at(599)
        await self.until(lambda: self.facts()["active_seconds"] == 599)
        async with self.local_writer():
            self.at(600)
            await asyncio.sleep(0.1)
            self.assertFalse(supervisor._task.done())
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT total_ns FROM active_time_runs").fetchone()[0],
                                 599_000_000_000)
            self.assertEqual(self.health.snapshot().status, "healthy")
            self.retained()
            self.at(606)
        await asyncio.wait_for(supervisor.wait(), 15)
        self.assertEqual(self.facts()["active_seconds"], 606)
        self.assertEqual(self.service.get(self.run["id"])["status"], "failed")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT stop_reason FROM runs").fetchone()[0],
                             "RUN_ACTIVE_TIME_EXCEEDED")
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)

    async def test_original_deadline_is_checked_after_writer_wait(self):
        supervisor = await self.watch()
        with self.db.snapshot() as connection:
            deadline = connection.execute("SELECT deadline_at FROM run_configurations").fetchone()[0]
        async with self.local_writer():
            self.at(4)
            self.scheduler.clock = lambda: datetime.fromisoformat(deadline.replace("Z", "+00:00"))
            await asyncio.sleep(0.1)
            self.assertFalse(supervisor._task.done())
            self.assertEqual(self.health.snapshot().status, "healthy")
            self.retained()
        await asyncio.wait_for(supervisor.wait(), 15)
        self.assertEqual(self.facts()["active_seconds"], 4)
        self.assertEqual(self.service.get(self.run["id"])["status"], "failed")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT stop_reason FROM runs").fetchone()[0],
                             "RUN_DEADLINE_EXCEEDED")

    async def test_cancelled_hold_acquisition_cannot_acknowledge_after_writer_releases(self):
        self.supervisor = RunSupervisor(self.activity, self.make_failure(), self.identity, flush_interval=1)
        initial, acknowledging = asyncio.Event(), asyncio.Event()
        original_checkpoint = self.supervisor._checkpoint
        original_acknowledge = self.supervisor._acknowledge_update_hold

        async def checkpoint():
            result = await original_checkpoint()
            initial.set()
            return result

        async def acknowledge():
            acknowledging.set()
            await original_acknowledge()

        self.health.hold("writer-freeze")
        self.addCleanup(self.health.release, "writer-freeze")
        with patch.object(self.supervisor, "_checkpoint", checkpoint), patch.object(
                self.supervisor, "_acknowledge_update_hold", acknowledge):
            self.supervisor.start()
            self.addAsyncCleanup(self.supervisor.stop_and_drain)
            await asyncio.wait_for(initial.wait(), 5)

            async def acquire():
                async with self.supervisor.hold_updates("writer-freeze"):
                    self.fail("Cancelled hold must never become acknowledged")

            async with self.local_writer():
                task = asyncio.create_task(acquire())
                await asyncio.wait_for(acknowledging.wait(), 5)
                original_ack = self.supervisor._update_ack
                task.cancel()
                await asyncio.sleep(0.05)
                self.assertIsNone(self.supervisor._update_hold)
                self.assertFalse(original_ack.done())
                self.assertFalse(task.done())
                self.at(7)
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        self.assertFalse(original_ack.done())
        self.assertEqual(self.facts()["active_seconds"], 7)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertNotIn(self.identity, self.gateway._stopped)
        self.retained()


if __name__ == "__main__":
    unittest.main()
