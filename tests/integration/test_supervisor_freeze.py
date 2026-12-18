"""An original supervisor suspends writes only at actual idle boundaries."""

import asyncio
import unittest
from unittest.mock import patch

from devflow.application.common.errors import AdmissionDenied
from tests.integration.test_run_supervision import SupervisorFixture


class SupervisorFreezeTests(SupervisorFixture, unittest.IsolatedAsyncioTestCase):
    def durable_clock(self):
        with self.db.snapshot() as connection:
            return [tuple(row) for row in connection.execute("SELECT * FROM active_time_runs")], [
                tuple(row) for row in connection.execute("SELECT * FROM active_time_intervals")]

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        await self.watch()

    async def test_real_three_store_freeze_has_no_ticks_and_release_keeps_original_clock(self):
        self.health.hold("backup-test")
        self.addCleanup(self.health.release, "backup-test")
        self.at(5)
        async with self.supervisor.hold_updates("backup-test") as held:
            held.require_held()
            self.assertEqual(self.facts()["total_ns"], 5_000_000_000)
            with self.db.write_barrier.hold() as business, self.store.write_barrier.hold() as artifacts:
                async with self.saver.hold_frozen_store() as checkpoints:
                    before = self.durable_clock()
                    self.at(9)
                    await asyncio.sleep(0.07)
                    self.assertEqual(self.durable_clock(), before)
                    held.require_held()
                    business.require_held()
                    artifacts.require_held()
                    checkpoints.require_held()
                    await checkpoints.backup_to(self.root / "frozen-copy.sqlite3")
        with self.assertRaisesRegex(AdmissionDenied, "HOLD_NOT_HELD"):
            held.require_held()
        self.assertEqual(self.facts()["total_ns"], 9_000_000_000)
        self.assertEqual(self.service.get(self.run["id"])["pause_status"], "active")
        self.assertEqual(self.health.snapshot().maintenance_reasons, frozenset({"backup-test"}))
        self.assertFalse(self.coordinator._closed)

    async def test_missing_maintenance_and_duplicate_hold_are_rejected(self):
        with self.assertRaisesRegex(AdmissionDenied, "MAINTENANCE_REQUIRED"):
            async with self.supervisor.hold_updates("missing"):
                self.fail("Missing admission hold")
        self.health.hold("backup-test")
        self.addCleanup(self.health.release, "backup-test")
        async with self.supervisor.hold_updates("backup-test"):
            with self.assertRaisesRegex(AdmissionDenied, "HOLD_CONFLICT"):
                async with self.supervisor.hold_updates("backup-test"):
                    self.fail("Nested update hold")

    async def test_cancelled_freeze_body_releases_only_hold_and_original_watch_continues(self):
        self.health.hold("backup-test")
        self.health.hold("other-maintenance")
        self.addCleanup(self.health.release, "backup-test")
        self.addCleanup(self.health.release, "other-maintenance")
        entered = asyncio.Event()

        async def capture():
            async with self.supervisor.hold_updates("backup-test"):
                entered.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(capture())
        await asyncio.wait_for(entered.wait(), 5)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.at(7)
        await self.until(lambda: self.facts()["total_ns"] == 7_000_000_000)
        self.assertEqual(self.health.snapshot().maintenance_reasons, frozenset({"backup-test", "other-maintenance"}))
        self.assertNotIn(self.identity, self.gateway._stopped)

    async def test_pending_settlement_refuses_hold_without_detaching_original(self):
        self.health.hold("backup-test")
        self.addCleanup(self.health.release, "backup-test")
        release = asyncio.Event()
        task = asyncio.create_task(release.wait())
        self.supervisor._settlement = task
        try:
            with self.assertRaisesRegex(AdmissionDenied, "SETTLEMENT_PENDING"):
                async with self.supervisor.hold_updates("backup-test"):
                    self.fail("Pending settlement accepted")
            self.assertFalse(task.done())
            self.assertIs(self.supervisor._settlement, task)
        finally:
            release.set()
            await task
            self.supervisor._settlement = None

    async def test_unverified_owner_does_not_suspend_or_stop_the_watch(self):
        self.health.hold("backup-test")
        self.addCleanup(self.health.release, "backup-test")
        with patch.object(self.tool_gateway, "quiescence_check", side_effect=AdmissionDenied("TOOL_QUIESCENCE_UNVERIFIED")):
            with self.assertRaisesRegex(AdmissionDenied, "TOOL_QUIESCENCE_UNVERIFIED"):
                async with self.supervisor.hold_updates("backup-test"):
                    self.fail("Unverified owner accepted")
        self.at(8)
        await self.until(lambda: self.facts()["total_ns"] == 8_000_000_000)
        self.assertNotIn(self.identity, self.gateway._stopped)

    async def test_due_budget_refuses_freeze_then_original_watch_finishes(self):
        self.health.hold("backup-test")
        self.addCleanup(self.health.release, "backup-test")
        self.at(600)
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_DUE"):
            async with self.supervisor.hold_updates("backup-test"):
                self.fail("Due failure was frozen")
        await asyncio.wait_for(self.supervisor.wait(), 15)
        self.assertEqual(self.service.get(self.run["id"])["status"], "failed")

    async def test_maintenance_removal_invalidates_live_hold(self):
        self.health.hold("backup-test")
        with self.assertRaisesRegex(AdmissionDenied, "MAINTENANCE_REQUIRED"):
            async with self.supervisor.hold_updates("backup-test") as proof:
                self.health.release("backup-test")
                with self.assertRaisesRegex(AdmissionDenied, "MAINTENANCE_REQUIRED"):
                    proof.require_held()
        self.at(2)
        await self.until(lambda: self.facts()["total_ns"] == 2_000_000_000)

    async def test_budget_reached_while_held_is_processed_before_release_returns(self):
        self.health.hold("backup-test")
        self.addCleanup(self.health.release, "backup-test")
        async with self.supervisor.hold_updates("backup-test"):
            self.at(600)
            await asyncio.sleep(0.05)
            self.assertEqual(self.facts()["total_ns"], 0)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT stop_reason FROM runs").fetchone()[0], "RUN_ACTIVE_TIME_EXCEEDED")
        await asyncio.wait_for(self.supervisor.wait(), 15)
        self.assertEqual(self.service.get(self.run["id"])["status"], "failed")

    async def test_cancelled_acquisition_does_not_leave_an_unacknowledged_hold(self):
        self.health.hold("backup-test")
        self.addCleanup(self.health.release, "backup-test")
        original = self.supervisor._acknowledge_update_hold
        observed = asyncio.Event()

        async def delayed():
            observed.set()

        async def acquire():
            async with self.supervisor.hold_updates("backup-test"):
                self.fail("Unacknowledged hold accepted")

        with patch.object(self.supervisor, "_acknowledge_update_hold", delayed):
            task = asyncio.create_task(acquire())
            await asyncio.wait_for(observed.wait(), 5)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertIsNone(self.supervisor._update_hold)
        self.assertEqual(self.supervisor._acknowledge_update_hold, original)
        self.assertFalse(self.supervisor._task.done())

    async def test_shared_storage_fault_during_hold_invalidates_proof_and_resumption(self):
        self.health.hold("backup-test")
        self.addCleanup(self.health.release, "backup-test")
        with self.assertRaises(AdmissionDenied):
            async with self.supervisor.hold_updates("backup-test") as proof:
                self.health.storage_fault("TEST_FREEZE_FAULT")
                with self.assertRaisesRegex(AdmissionDenied, "MAINTENANCE_REQUIRED"):
                    proof.require_held()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.retained()


if __name__ == "__main__":
    unittest.main()
