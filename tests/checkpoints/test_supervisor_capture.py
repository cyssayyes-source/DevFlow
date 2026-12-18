"""B capture consumers of A 64f652b and leased checkpoint backup f77ce0a."""

import asyncio
from contextlib import closing
from datetime import datetime
import sqlite3
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.runtime.pause import RunPauseService
from devflow.application.runs.control import PauseCommand
from tests.integration.test_run_supervision import SupervisorFixture


class SupervisorCaptureTests(SupervisorFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        await self.watch()
        self.health.hold("b-capture")
        self.addCleanup(self.health.release, "b-capture")

    def persisted(self):
        with self.db.snapshot() as connection:
            return {table: [dict(row) for row in connection.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                for table in ("active_time_runs", "active_time_intervals", "budget_accounts", "runs",
                              "run_events", "workspace_claims", "messages")}

    async def copy_checkpoints(self, proof):
        original = {}
        for table in ("checkpoints", "writes"):
            async with self.saver.conn.execute("SELECT * FROM " + table + " ORDER BY rowid") as cursor:
                original[table] = await cursor.fetchall()
        self.assertTrue(original["checkpoints"])
        destination = self.root / "captured-checkpoints.sqlite3"
        await proof.backup_to(destination)
        proof.require_held()
        with closing(sqlite3.connect(destination)) as copied:
            for table, rows in original.items():
                self.assertEqual(copied.execute("SELECT * FROM " + table + " ORDER BY rowid").fetchall(), rows)
            self.assertEqual(copied.execute("PRAGMA quick_check").fetchone(), ("ok",))

    async def assert_failed(self, reason, total_ns):
        # Exit must acknowledge the original tick before ordinary admission reopens.
        current = self.persisted()
        self.assertEqual(current["runs"][0]["stop_reason"], reason)
        self.assertEqual(current["active_time_runs"][0]["total_ns"], total_ns)
        await asyncio.wait_for(self.supervisor.wait(), 15)
        final = self.persisted()
        self.assertEqual(final["runs"][0]["status"], "failed")
        self.assertIsNone(final["runs"][0]["cancel_requested_at"])
        self.assertEqual(final["workspace_claims"], [])
        self.assertEqual(len(final["active_time_intervals"]), 1)
        finished = [loads(row["payload"]) for row in final["run_events"] if row["type"] == "run.finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual((finished[0]["status"], finished[0]["validation_status"]), ("failed", "not_run"))
        formal = [row for row in final["messages"] if row["usage_class"] == "run_result" and row["status"] == "final"]
        self.assertEqual([row["id"] for row in formal], [finished[0]["result_message_id"]])
        self.assertEqual(self.health.snapshot().maintenance_reasons, frozenset({"b-capture"}))
        self.assertEqual(self.requests, [])
        self.assertEqual(self.credential_reads, [])

    async def test_acquire_timeout_preserves_original_watcher_and_allows_another_hold(self):
        original = self.supervisor._task
        with patch.object(self.supervisor, "_acknowledge_update_hold", return_value=None) as acknowledge:
            with self.assertRaises(TimeoutError):
                async with self.supervisor.hold_updates("b-capture", timeout=0.02):
                    self.fail("Unacknowledged hold accepted")
            acknowledge.assert_called()
        self.assertIsNone(self.supervisor._update_hold)
        self.at(3)
        await self.until(lambda: self.facts()["total_ns"] == 3_000_000_000)
        self.assertIs(self.supervisor._task, original)
        self.assertNotIn(self.identity, self.gateway._stopped)
        async with self.supervisor.hold_updates("b-capture") as proof:
            proof.require_held()
        self.retained()

    async def test_cancel_before_ack_releases_only_its_hold_and_keeps_original_watcher(self):
        original = self.supervisor._task
        observed = asyncio.Event()

        async def acquire():
            async with self.supervisor.hold_updates("b-capture"):
                self.fail("Unacknowledged hold accepted")

        with patch.object(self.supervisor, "_acknowledge_update_hold", side_effect=observed.set):
            task = asyncio.create_task(acquire())
            try:
                await asyncio.wait_for(observed.wait(), 5)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self.assertIsNone(self.supervisor._update_hold)
        self.at(4)
        await self.until(lambda: self.facts()["total_ns"] == 4_000_000_000)
        self.assertIs(self.supervisor._task, original)
        self.assertNotIn(self.identity, self.gateway._stopped)
        async with self.supervisor.hold_updates("b-capture") as proof:
            proof.require_held()
        self.retained()

    async def test_active_limit_during_three_store_capture_is_processed_on_release(self):
        self.at(5)
        async with self.supervisor.hold_updates("b-capture") as watcher:
            with self.db.write_barrier.hold() as business, self.store.write_barrier.hold() as artifacts:
                async with self.saver.hold_frozen_store() as checkpoints:
                    before = self.persisted()
                    self.at(600)
                    await asyncio.sleep(0.05)
                    await self.copy_checkpoints(checkpoints)
                    self.assertEqual(self.persisted(), before)
                    watcher.require_held()
                    business.require_held()
                    artifacts.require_held()
        await self.assert_failed("RUN_ACTIVE_TIME_EXCEEDED", 600_000_000_000)
        self.assertEqual(self.service.get(self.run["id"])["pause_status"], "active")

    async def test_paused_interval_stays_closed_and_deadline_is_processed_on_release(self):
        self.health.release("b-capture")
        self.at(4)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        await RunPauseService(self.scheduler, coordinator=self.coordinator, models=self.gateway,
            tools=self.tool_gateway).confirm_pause(self.identity, expected_pause_generation=1)
        paused_interval = self.facts()["interval"]
        self.health.hold("b-capture")
        with self.db.snapshot() as connection:
            deadline = connection.execute("SELECT deadline_at FROM run_configurations").fetchone()[0]
        async with self.supervisor.hold_updates("b-capture") as watcher:
            with self.db.write_barrier.hold() as business, self.store.write_barrier.hold() as artifacts:
                async with self.saver.hold_frozen_store() as checkpoints:
                    before = self.persisted()
                    self.at(900)
                    self.scheduler.clock = lambda: datetime.fromisoformat(deadline.replace("Z", "+00:00"))
                    await asyncio.sleep(0.05)
                    await self.copy_checkpoints(checkpoints)
                    self.assertEqual(self.persisted(), before)
                    watcher.require_held()
                    business.require_held()
                    artifacts.require_held()
        await self.assert_failed("RUN_DEADLINE_EXCEEDED", 4_000_000_000)
        self.assertEqual(self.facts()["interval"], paused_interval)
        self.assertEqual(self.service.get(self.run["id"])["pause_status"], "paused")


if __name__ == "__main__":
    unittest.main()
