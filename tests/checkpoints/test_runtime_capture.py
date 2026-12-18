"""B consumers of A e7e8864 using the original graph store and SQLite copy."""

import asyncio
from contextlib import closing
import sqlite3
import threading
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.infrastructure.write_barrier import WriteBarrierError
from devflow.runtime.capture import RuntimeCapture
from devflow.application.common.errors import AdmissionDenied
from tests.integration.test_run_supervision import SupervisorFixture


class RuntimeCheckpointCaptureTests(SupervisorFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        await self.watch()
        self.capture = RuntimeCapture(self.activity, self.store, self.saver)

    def business_rows(self):
        with self.db.snapshot() as connection:
            return tuple(connection.iterdump())

    async def checkpoint_rows(self):
        return {table: await self.saver.conn.execute_fetchall("SELECT * FROM " + table + " ORDER BY rowid")
                for table in ("checkpoints", "writes")}

    def assert_copy(self, destination, original):
        with closing(sqlite3.connect(destination)) as copied:
            self.assertEqual(copied.execute("PRAGMA quick_check").fetchall(), [("ok",)])
            self.assertEqual(copied.execute("PRAGMA journal_mode").fetchone(), ("delete",))
            for table, rows in original.items():
                self.assertEqual(copied.execute("SELECT * FROM " + table + " ORDER BY rowid").fetchall(), rows)
        self.assertFalse(destination.with_name(destination.name + "-wal").exists())

    async def test_nested_question_wait_copy_preserves_all_namespaces_and_original_wait(self):
        self.question_before_plan = True
        for _ in range(16):
            if self.position.kind == "human_wait":
                break
            await self.next_segment()
        else:
            self.fail("The real nested question did not enter its wait")
        position = self.position
        binding = position.waits[0].binding
        waiting = await self.driver.inspect_wait(binding)
        self.assertEqual(waiting.status, "entered")
        self.assertTrue(position.waits[0].checkpoint_namespace)
        original = await self.checkpoint_rows()
        self.assertGreater(len({row[1] for row in original["checkpoints"]}), 1)
        self.assertTrue(original["writes"])
        question = self.human.get(self.identity, binding)
        interval = self.facts()["interval"]
        self.assertEqual(interval["status"], "closed")
        requests, credentials = len(self.requests), len(self.credential_reads)
        destination = self.root / "nested-wait.sqlite3"
        proofs = []

        async def collect(proof):
            proofs.append(proof)
            before = self.business_rows()
            self.at(23)
            with patch.object(self.saver.serde, "loads_typed", side_effect=AssertionError("Copy must keep checkpoint payloads opaque")):
                await proof.backup_checkpoints_to(destination)
                proof.require_held()
            self.assertEqual(self.business_rows(), before)
            self.assertEqual(await self.checkpoint_rows(), original)
            self.assert_copy(destination, original)
            with self.assertRaisesRegex(RuntimeError, "frozen"):
                self.saver.acquire_driver(self.identity.graph_thread_id)

        await self.capture.run(collect)
        self.assertEqual(await self.driver.inspect(), position)
        self.assertEqual(await self.driver.inspect_wait(binding), waiting)
        self.assertEqual(self.human.get(self.identity, binding), question)
        self.assertEqual(self.facts()["interval"], interval)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (requests, credentials))
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        self.retained()
        with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_NOT_HELD"):
            proofs[0].require_held()
        self.saver.acquire_driver("released-store-probe")
        self.saver.release_driver("released-store-probe")

    async def test_cancelled_waiters_retain_actual_sqlite_copy_and_all_fences_until_due_resume(self):
        entered, release = threading.Event(), threading.Event()
        original_backup = self.saver.conn.backup
        destination = self.root / "retained-copy.sqlite3"
        checkpoints = await self.checkpoint_rows()
        self.assertTrue(checkpoints["checkpoints"])
        watcher = self.supervisor._task
        observed = {}

        def progress(*_):
            entered.set()
            if not release.wait(15):
                raise RuntimeError("Test did not release the original SQLite backup")

        async def backup(*args, **kwargs):
            production_progress = kwargs.pop("progress")
            def observed_progress(*args):
                progress(*args)
                production_progress(*args)
            return await original_backup(*args, **kwargs, progress=observed_progress)

        async def collect(proof):
            observed["before"] = self.business_rows()
            await proof.backup_checkpoints_to(destination)
            proof.require_held()

        with patch.object(self.saver.conn, "backup", side_effect=backup):
            caller = asyncio.create_task(self.capture.run(collect))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                passive = asyncio.create_task(self.capture.wait())
                await asyncio.sleep(0)
                passive.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await passive
                self.at(600)
                await asyncio.sleep(0.03)
                self.assertEqual(self.business_rows(), observed["before"])
                self.assertFalse(self.capture._task.done())
                self.assertIs(self.supervisor._task, watcher)
                self.assertFalse(watcher.done())
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_BUSY"):
                    await self.capture.run(collect)
                with self.assertRaises(WriteBarrierError):
                    with self.db.transaction():
                        self.fail("Business writes opened during SQLite copy")
                with self.assertRaises(WriteBarrierError):
                    self.store.publish_raw(self.identity.run_id, b"must not publish")
                with self.assertRaisesRegex(RuntimeError, "frozen"):
                    self.saver.acquire_driver("unrelated-thread")
                with self.assertRaisesRegex(RuntimeError, "frozen"):
                    await self.saver.aput_writes({"configurable": {"thread_id": "unrelated-thread",
                        "checkpoint_ns": "", "checkpoint_id": "orphan"}}, [("value", 1)], "task")
            finally:
                release.set()
                await self.capture.wait()
                await asyncio.gather(caller, return_exceptions=True)
        self.assert_copy(destination, checkpoints)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT stop_reason FROM runs WHERE id=?",
                (self.run["id"],)).fetchone()[0], "RUN_ACTIVE_TIME_EXCEEDED")
        self.assertEqual(self.facts()["total_ns"], 600_000_000_000)
        await asyncio.wait_for(self.supervisor.wait(), 15)
        self.assertIs(self.supervisor._task, watcher)
        with self.db.snapshot() as connection:
            finished = connection.execute("SELECT payload FROM run_events WHERE type='run.finished'").fetchall()
            self.assertEqual(len(finished), 1)
            self.assertEqual((loads(finished[0][0])["status"], loads(finished[0][0])["validation_status"]), ("failed", "not_run"))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertIsNone(connection.execute("SELECT cancel_requested_at FROM runs").fetchone()[0])
        self.assertEqual(self.requests, [])
        self.assertEqual(self.credential_reads, [])
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        self.assertEqual(self.health.snapshot().status, "healthy")


if __name__ == "__main__":
    unittest.main()
