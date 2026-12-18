"""Original runtime owners and all three storage freezes, without an exporter."""

import asyncio
from contextlib import asynccontextmanager, closing
import gc
import sqlite3
import threading
import unittest
from unittest.mock import patch

from devflow.infrastructure.write_barrier import WriteBarrierError
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.capture import RuntimeCapture
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.runtime.supervision import RunSupervisor
from tests.integration.test_run_supervision import SupervisorFixture


class RuntimeCaptureTests(SupervisorFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        await self.watch()
        self.capture = RuntimeCapture(self.activity, self.store, self.saver)

    def dump(self):
        with self.db.snapshot() as connection:
            return tuple(connection.iterdump())

    async def test_actual_two_run_capture_copies_checkpoints_and_restores_original_clocks(self):
        other_identity = self.scheduler.schedule(self.new_run("third")["id"])
        self.timer.configure(other_identity)
        other = RunSupervisor(self.activity, self.make_failure(), other_identity, flush_interval=0.02)
        other.start()
        self.addAsyncCleanup(other.stop_and_drain)
        proofs = []
        target = self.root / "checkpoint-copy.sqlite3"

        async def collect(proof):
            proofs.append(proof)
            before = self.dump()
            blobs = {path.name: path.read_bytes() for path in (self.root / "artifacts").iterdir()}
            self.at(5)
            await asyncio.sleep(0.04)
            self.assertEqual(self.dump(), before)
            self.assertEqual({path.name: path.read_bytes() for path in (self.root / "artifacts").iterdir()}, blobs)
            with self.assertRaisesRegex(AdmissionDenied, "INGRESS_CLOSED"):
                GraphCoordinator(self.scheduler, self.driver_factory)
            with self.assertRaises(WriteBarrierError):
                with self.db.transaction():
                    self.fail("Business writer admitted")
            with self.assertRaises(WriteBarrierError):
                self.store.publish_raw(self.identity.run_id, b"blocked")
            await proof.backup_checkpoints_to(target)
            with closing(sqlite3.connect(target)) as copied:
                self.assertEqual(copied.execute("PRAGMA quick_check").fetchall(), [("ok",)])
                for table in ("checkpoints", "writes"):
                    original = await self.saver.conn.execute_fetchall("SELECT * FROM " + table)
                    self.assertEqual(copied.execute("SELECT * FROM " + table).fetchall(), original)
            proof.require_held()
            return "captured"

        self.assertEqual(await self.capture.run(collect), "captured")
        self.assertEqual(self.facts()["active_seconds"], 5)
        self.assertFalse(other._task.done())
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_NOT_HELD"):
            proofs[0].require_held()

    async def test_busy_original_operation_is_refused_before_maintenance_changes(self):
        before = self.health.snapshot()
        with self.health.lifecycle.operation():
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                await self.capture.run(lambda proof: asyncio.sleep(0))
        self.assertEqual(self.health.snapshot(), before)
        self.assertFalse(self.coordinator._closed)

    async def test_live_run_without_original_watcher_is_not_an_empty_capture(self):
        other = self.scheduler.schedule(self.new_run("third")["id"])
        self.timer.configure(other)
        with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_RUN_OWNER_REQUIRED"):
            await self.capture.run(lambda proof: asyncio.sleep(0))
        self.assertFalse(self.health.snapshot().maintenance_reasons)

    async def test_unsettled_persistent_history_survives_missing_local_owner(self):
        other = self.scheduler.schedule(self.new_run("third")["id"])
        coordinator = GraphCoordinator(self.scheduler, self.driver_factory)
        reservation = self.scheduler.reserve(other, segment_id="lost-owner", operation="start", request={})
        self.scheduler.mark_unknown(reservation, error_code="WRITE_UNVERIFIED")
        del coordinator
        gc.collect()
        before = self.dump()
        with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_UNSETTLED_HISTORY"):
            await self.capture.run(lambda proof: asyncio.sleep(0))
        self.assertEqual(self.dump(), before)
        self.assertFalse(self.health.snapshot().maintenance_reasons)

    async def test_passive_cancellation_keeps_fences_and_due_failure_resumes_after_release(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def collect(proof):
            entered.set()
            await release.wait()
            proof.require_held()

        waiter = asyncio.create_task(self.capture.run(collect))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            before = self.dump()
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            self.at(600)
            await asyncio.sleep(0.05)
            self.assertEqual(self.dump(), before)
            with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_BUSY"):
                await self.capture.run(collect)
            with self.assertRaises(WriteBarrierError):
                with self.db.transaction():
                    pass
        finally:
            release.set()
            await self.capture.wait()
            await asyncio.gather(waiter, return_exceptions=True)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT stop_reason FROM runs").fetchone()[0], "RUN_ACTIVE_TIME_EXCEEDED")
        await asyncio.wait_for(self.supervisor.wait(), 10)
        self.assertEqual(self.service.get(self.run["id"])["status"], "failed")
        self.assertFalse(self.health.snapshot().maintenance_reasons)

    async def test_callback_child_cannot_use_live_capability_and_other_maintenance_survives(self):
        async def collect(proof):
            async def foreign():
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_NOT_HELD"):
                    proof.require_held()
            await asyncio.create_task(foreign())
            self.health.hold("independent_shutdown")

        with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_MAINTENANCE_CHANGED"):
            await self.capture.run(collect)
        self.assertEqual(self.health.snapshot().maintenance_reasons, frozenset({"independent_shutdown"}))
        self.health.release("independent_shutdown")
        with self.db.transaction() as tx:
            tx.commit()

    async def test_busy_artifact_writer_times_out_without_losing_worker_or_opening_early(self):
        entered, release = threading.Event(), threading.Event()

        def writer():
            with self.store.write_barrier.writer():
                entered.set()
                release.wait(10)

        task = asyncio.create_task(asyncio.to_thread(writer))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))
            with self.assertRaises((TimeoutError, WriteBarrierError)):
                await self.capture.run(lambda proof: asyncio.sleep(0), timeout=0.05)
            self.assertFalse(self.health.snapshot().maintenance_reasons)
            self.assertFalse(self.supervisor._task.done())
        finally:
            release.set()
            await task
        await self.capture.run(lambda proof: asyncio.sleep(0))

    async def test_resume_failure_releases_stores_but_preserves_fault_stop(self):
        original = self.supervisor._checkpoint
        fail = False

        def checkpoint():
            if fail:
                raise sqlite3.OperationalError("resume storage fault")
            return original()

        async def collect(proof):
            nonlocal fail
            fail = True

        with patch.object(self.supervisor, "_checkpoint", side_effect=checkpoint):
            with self.assertRaises((AdmissionDenied, sqlite3.OperationalError)):
                await self.capture.run(collect)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        with self.db.transaction() as tx:
            tx.commit()
        with self.store.write_barrier.writer():
            pass
        async with self.saver.hold_frozen_store() as frozen:
            frozen.require_held()

    async def test_ack_timeout_with_failed_original_resume_cannot_reopen_health(self):
        entered = False
        original = self.supervisor._checkpoint

        def no_ack():
            nonlocal entered
            entered = True

        def checkpoint():
            if entered:
                raise AdmissionDenied("ACTIVE_TIME_OWNER_LOST")
            return original()

        with patch.object(self.supervisor, "_acknowledge_update_hold", side_effect=no_ack), \
                patch.object(self.supervisor, "_checkpoint", side_effect=checkpoint):
            with self.assertRaises(AdmissionDenied):
                await self.capture.run(lambda proof: asyncio.sleep(0), timeout=0.03)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._closed)
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        with self.db.transaction() as tx:
            tx.commit()

    async def test_ack_timeout_with_verified_resume_keeps_original_watcher_usable(self):
        with patch.object(self.supervisor, "_acknowledge_update_hold"):
            with self.assertRaises(TimeoutError):
                await self.capture.run(lambda proof: asyncio.sleep(0), timeout=0.03)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.coordinator._closed)
        self.assertFalse(self.supervisor._task.done())
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        await self.capture.run(lambda proof: asyncio.sleep(0))

    async def test_unrelated_same_directory_store_cannot_replace_original_graph_store(self):
        original = await self.saver.conn.execute_fetchall("SELECT * FROM checkpoints")
        self.assertTrue(original)
        before = self.dump()
        async with open_checkpoint_store(self.root / "unrelated-empty.sqlite3") as other:
            with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_STORE_MISMATCH"):
                RuntimeCapture(self.activity, self.store, other)
            self.assertEqual(await other.conn.execute_fetchall("SELECT * FROM checkpoints"), [])
        self.assertEqual(self.dump(), before)
        self.assertEqual(await self.saver.conn.execute_fetchall("SELECT * FROM checkpoints"), original)
        self.assertEqual(self.health.snapshot().status, "healthy")
        await self.capture.run(lambda proof: asyncio.sleep(0))

    async def test_source_fault_broadcasts_before_delayed_fence_exit_and_only_once(self):
        exiting, release = asyncio.Event(), asyncio.Event()
        original = self.saver.hold_frozen_store
        initial_revision = self.health.snapshot().revision

        @asynccontextmanager
        async def delayed_exit():
            async with original() as proof:
                try:
                    yield proof
                finally:
                    exiting.set()
                    await release.wait()

        async def collect(proof):
            with self.db.snapshot() as connection:
                connection.execute("SELECT * FROM missing_capture_source_table")

        with patch.object(self.saver, "hold_frozen_store", delayed_exit):
            task = asyncio.create_task(self.capture.run(collect))
            try:
                await asyncio.wait_for(exiting.wait(), 5)
                self.assertEqual(self.health.snapshot().status, "storage_fault")
                self.assertEqual(self.health.snapshot().revision, initial_revision + 1)
                self.assertTrue(self.coordinator._closed)
                self.assertTrue(self.gateway._closed)
                self.assertTrue(self.tool_gateway._closed)
                with self.assertRaises(WriteBarrierError):
                    with self.db.transaction():
                        pass
                self.assertFalse(task.done())
            finally:
                release.set()
                result = await asyncio.gather(task, return_exceptions=True)
            self.assertIsInstance(result[0], (sqlite3.OperationalError, AdmissionDenied))
        self.assertEqual(self.health.snapshot().revision, initial_revision + 1)
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        with self.db.transaction() as tx:
            tx.commit()
        async with self.saver.hold_frozen_store() as frozen:
            frozen.require_held()

    async def test_source_directory_loss_faults_before_fences_release(self):
        exiting, release = asyncio.Event(), asyncio.Event()
        original = self.saver.hold_frozen_store
        source, moved = self.root / "artifacts", self.root / "moved-artifacts"
        initial_revision = self.health.snapshot().revision

        @asynccontextmanager
        async def delayed_exit():
            async with original() as proof:
                try:
                    yield proof
                finally:
                    exiting.set()
                    await release.wait()

        async def collect(proof):
            source.rename(moved)
            proof.require_held()

        with patch.object(self.saver, "hold_frozen_store", delayed_exit):
            task = asyncio.create_task(self.capture.run(collect))
            try:
                await asyncio.wait_for(exiting.wait(), 5)
                self.assertEqual(self.health.snapshot().status, "storage_fault")
                self.assertEqual(self.health.snapshot().revision, initial_revision + 1)
                self.assertTrue(self.coordinator._closed)
                self.assertTrue(self.gateway._closed)
                self.assertTrue(self.tool_gateway._closed)
                self.assertFalse(task.done())
            finally:
                if moved.exists():
                    moved.rename(source)
                release.set()
                result = await asyncio.gather(task, return_exceptions=True)
            self.assertIsInstance(result[0], (StorageError, AdmissionDenied))
        self.assertEqual(self.health.snapshot().revision, initial_revision + 1)
        self.assertFalse(self.health.snapshot().maintenance_reasons)

    async def test_destination_os_error_does_not_reclassify_healthy_source(self):
        async def collect(proof):
            proof.require_held()
            raise PermissionError("destination unavailable")

        before = self.health.snapshot()
        with self.assertRaises(PermissionError):
            await self.capture.run(collect)
        self.assertEqual(self.health.snapshot(), before)
        self.assertFalse(self.coordinator._closed)
        self.assertFalse(self.supervisor._task.done())
        await self.capture.run(lambda proof: asyncio.sleep(0))


if __name__ == "__main__":
    unittest.main()
