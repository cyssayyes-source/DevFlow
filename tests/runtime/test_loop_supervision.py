"""Original watcher measures explicit loop-only Runs without cumulative time caps."""

import asyncio
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.failure import RunFailureService
from devflow.runtime.pause import RunPauseService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from devflow.runtime.supervision import RunSupervisor
from tests.runtime import test_attempt_agent_runtime as support


NS = 1_000_000_000


class LoopSupervisionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = support.AttemptAgentRuntimeTests()
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        f.setUp()
        self.f, self.now = f, 100 * NS

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        f = self.f
        self.context = open_checkpoint_store(f.path)
        f.saver = await self.context.__aenter__()
        self.addAsyncCleanup(self.context.__aexit__, None, None, None)
        f.coordinator_for_store()
        self.timer = RunActiveTime(f.scheduler, monotonic_ns=lambda: self.now)
        self.activity = RunActivityService(f.scheduler, self.timer, coordinator=f.coordinator,
            models=f.gateway, tools=f.tool_gateway)
        self.timer.configure(f.identity)
        self.addAsyncCleanup(f.close_graph)
        # Use the original coordinator and graph's real initialize operation.
        from dataclasses import asdict
        f.position = await f.coordinator.start(f.identity, f.segment(), {
            "identity": asdict(f.identity), "trigger_ref": "loop_trigger",
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
        })
        self.failure = RunFailureService(f.scheduler, f.store, coordinator=f.coordinator,
            models=f.gateway, tools=f.tool_gateway, projection_policy=f.display.policy)
        self.watcher = RunSupervisor(self.activity, self.failure, f.identity,
            flush_interval=0.02, drain_timeout=0.1)
        self.watcher.start()
        self.addAsyncCleanup(self.watcher.stop_and_drain)

    def facts(self):
        with self.f.db.transaction() as tx:
            return self.timer.snapshot(tx, self.f.identity)

    async def until_seconds(self, seconds):
        async with asyncio.timeout(5):
            while self.facts()["total_ns"] != seconds * NS:
                if self.watcher._task.done():
                    self.watcher._task.result()
                    self.fail("Original supervisor stopped")
                await asyncio.sleep(0.01)

    def assert_retained(self):
        f = self.f
        self.assertEqual(f.health.snapshot().status, "healthy")
        self.assertFalse(f.coordinator._closed)
        self.assertEqual((f.requests, f.transports, f.credential_reads), ([], [], []))
        with f.db.snapshot() as db:
            self.assertEqual(tuple(db.execute("SELECT status,stop_reason,result_message_id FROM runs WHERE id='loop'").fetchone()),
                             ("running", None, None))
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims WHERE run_id='loop'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM command_receipts WHERE scope='failure:loop'").fetchone()[0], 0)

    async def test_periodic_measurement_ignores_removed_caps_and_passive_cancel(self):
        original = self.watcher._task
        with patch.object(self.failure, "request_active_failure", side_effect=AssertionError("No active cap")), \
                patch.object(self.failure, "request_deadline_failure", side_effect=AssertionError("No Run deadline")):
            self.f.scheduler.clock = lambda: datetime(2040, 1, 1, tzinfo=timezone.utc)
            self.now += 10_000 * NS
            await self.until_seconds(10_000)
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(self.watcher.wait(), 0.03)
            self.assertIs(self.watcher._task, original)
            self.assertFalse(original.done())
            events = self.f.rows("run_events")
            await asyncio.sleep(0.06)
            self.assertEqual(self.f.rows("run_events"), events)
            updates = [row for row in events if row["type"] == "accounting.updated"]
            self.assertTrue(updates)
            self.assertTrue(all(row["schema_version"] == 3 for row in updates))
            self.assertIsNone(self.facts()["limit_ns"])
            self.assertEqual(self.f.accounting()["consumed"]["active_seconds"], 10_000)
            self.assert_retained()
        self.assertTrue(await self.watcher.stop_and_drain())
        self.assert_retained()

    async def test_freeze_has_no_writes_and_resumes_same_unbounded_interval(self):
        f = self.f
        owner = "loop-supervision-test"
        f.health.hold(owner)
        self.addCleanup(f.health.release, owner)
        self.now += 5 * NS
        original = self.watcher._task
        async with self.watcher.hold_updates(owner) as proof:
            interval = self.facts()["interval"]["id"]
            self.assertEqual(self.facts()["total_ns"], 5 * NS)
            with f.db.write_barrier.hold() as business, f.store.write_barrier.hold() as artifacts:
                async with f.saver.hold_frozen_store() as checkpoints:
                    with f.db.snapshot() as db:
                        before = "\n".join(db.iterdump())
                    saved = await f.checkpoint_rows()
                    self.now += 10_000 * NS
                    f.scheduler.clock = lambda: datetime(2040, 1, 1, tzinfo=timezone.utc)
                    await asyncio.sleep(0.06)
                    proof.require_held()
                    business.require_held()
                    artifacts.require_held()
                    checkpoints.require_held()
                    with f.db.snapshot() as db:
                        self.assertEqual("\n".join(db.iterdump()), before)
                    self.assertEqual(await f.checkpoint_rows(), saved)
        self.assertEqual(self.facts()["total_ns"], 10_005 * NS)
        self.assertEqual(self.facts()["interval"]["id"], interval)
        self.assertIs(self.watcher._task, original)
        with self.assertRaisesRegex(AdmissionDenied, "HOLD_NOT_HELD"):
            proof.require_held()
        self.assert_retained()

    async def test_confirmed_pause_excludes_idle_without_deadline_failure(self):
        f = self.f
        self.now += 4 * NS
        f.scheduler.set_pause(PauseCommand(f.identity.run_id, 0, "pause", "pause"))
        await RunPauseService(f.scheduler, coordinator=f.coordinator, models=f.gateway,
            tools=f.tool_gateway).confirm_pause(f.identity, expected_pause_generation=1)
        original = self.facts()
        self.assertEqual(original["total_ns"], 4 * NS)
        self.assertEqual(original["interval"]["status"], "closed")
        self.now += 1_000_000 * NS
        f.scheduler.clock = lambda: datetime(2040, 1, 1, tzinfo=timezone.utc)
        await asyncio.sleep(0.08)
        self.assertEqual(self.facts(), original)
        self.assertFalse(self.watcher._task.done())
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT pause_status FROM runs WHERE id='loop'").fetchone()[0], "paused")
        self.assert_retained()

    async def test_original_policy_corruption_faults_shared_owners(self):
        f = self.f
        with f.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_run_configuration")
            tx.execute("UPDATE run_configurations SET config_hash=? WHERE run_id='loop'", ("0" * 64,))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "RUN_LIMITS_CORRUPT"):
            await asyncio.wait_for(self.watcher.wait(), 5)
        self.assertEqual(f.health.snapshot().status, "storage_fault")
        self.assertTrue(f.coordinator._closed)
        self.assertTrue(f.gateway._closed)
        self.assertTrue(f.tool_gateway._closed)
        self.assertEqual((f.requests, f.credential_reads), ([], []))
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims WHERE run_id='loop'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
