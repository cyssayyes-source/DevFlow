"""Whole-store freeze and actual SQLite copies retain lease and queued work."""

import asyncio
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from langgraph.checkpoint.base import empty_checkpoint

from devflow.infrastructure.checkpoints.sqlite import CheckpointStoreInUse, open_checkpoint_store
from devflow.application.workspace_protection.checkpoint import CheckpointBackupError
from tests.checkpoints import test_absence


class CheckpointBackupTests(unittest.IsolatedAsyncioTestCase):
    config = staticmethod(test_absence.CheckpointAbsenceTests.config)

    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "checkpoints.sqlite3"
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.path))

    async def rows(self):
        result = {}
        for table in ("checkpoints", "writes"):
            async with self.saver.conn.execute("SELECT * FROM " + table + " ORDER BY rowid") as cursor:
                result[table] = await cursor.fetchall()
        return result

    async def test_actual_copy_preserves_all_threads_namespaces_and_opaque_bytes(self):
        for thread, namespace in (("first", ""), ("first", "child:task"), ("second", "other:task")):
            config = await self.saver.aput(self.config(thread, namespace), empty_checkpoint(), {}, {})
            await self.saver.aput_writes(config, [("value", {"number": 7})], "task")
        await self.saver.conn.execute("UPDATE checkpoints SET type='opaque',checkpoint=?,metadata=?", (b"\x00\xffopaque", b"not-json"))
        await self.saver.conn.commit()
        original = await self.rows()
        target = self.root / "copy.sqlite3"
        with patch.object(self.saver.serde, "loads_typed", side_effect=AssertionError("Backup must not decode payload")):
            async with self.saver.hold_frozen_store() as proof:
                self.assertEqual((proof.store_path, proof.store_instance_id), (str(self.path.resolve()), self.saver.store_instance_id))
                proof.require_held()
                await proof.backup_to(target)
                proof.require_held()
                with self.assertRaises(AttributeError):
                    proof.store_path = "foreign"
                self.assertFalse(self.saver.conn.in_transaction)
        with closing(sqlite3.connect(target)) as copied:
            for table, rows in original.items():
                self.assertEqual(copied.execute("SELECT * FROM " + table + " ORDER BY rowid").fetchall(), rows)
            self.assertEqual(copied.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(copied.execute("PRAGMA journal_mode").fetchone(), ("delete",))
        self.assertFalse(target.with_name(target.name + "-wal").exists())
        with self.assertRaisesRegex(RuntimeError, "not held"):
            proof.require_held()
        with self.assertRaisesRegex(RuntimeError, "not held"):
            await proof.backup_to(self.root / "stale.sqlite3")
        self.assertFalse((self.root / "stale.sqlite3").exists())

    async def test_freeze_blocks_all_writers_drivers_close_and_absence_but_allows_read(self):
        config = await self.saver.aput(self.config(), empty_checkpoint(), {}, {})
        async with self.saver.hold_frozen_store() as proof:
            self.assertIsNotNone(await self.saver.aget_tuple(config))
            for thread in ("thread", "other"):
                with self.assertRaisesRegex(RuntimeError, "frozen"):
                    self.saver.acquire_driver(thread)
                with self.assertRaisesRegex(RuntimeError, "frozen"):
                    await self.saver.aput(self.config(thread), empty_checkpoint(), {}, {})
                with self.assertRaisesRegex(RuntimeError, "frozen"):
                    await self.saver.aput_writes(self.config(thread, checkpoint_id="orphan"), [("x", 1)], "task")
                with self.assertRaisesRegex(RuntimeError, "frozen"):
                    await self.saver.adelete_thread(thread)
                with self.assertRaisesRegex(RuntimeError, "frozen"):
                    async with self.saver.hold_absent_thread(thread):
                        self.fail("Absence inspection overlaps whole-store freeze")
            with self.assertRaisesRegex(RuntimeError, "frozen"):
                await self.saver.close()
            with self.assertRaisesRegex(RuntimeError, "frozen"):
                async with self.saver.hold_frozen_store():
                    self.fail("Nested store freeze")
            proof.require_held()
        self.saver.acquire_driver("other")
        self.saver.release_driver("other")
        await self.saver.adelete_thread("thread")

    async def test_live_driver_and_absence_hold_refuse_entire_store_freeze(self):
        self.saver.acquire_driver("unrelated")
        try:
            with self.assertRaisesRegex(RuntimeError, "active or uncertain"):
                async with self.saver.hold_frozen_store():
                    pass
        finally:
            self.saver.release_driver("unrelated")
        async with self.saver.hold_absent_thread("other"):
            with self.assertRaisesRegex(RuntimeError, "active or uncertain"):
                async with self.saver.hold_frozen_store():
                    pass
        async with self.saver.hold_frozen_store() as proof:
            proof.require_held()

    async def test_cancelled_queued_writer_is_still_a_freeze_blocker(self):
        await self.saver.lock.acquire()
        writer = asyncio.create_task(self.saver.aput(self.config("other"), empty_checkpoint(), {}, {}))
        try:
            async with asyncio.timeout(2):
                while not self.saver.pending("other"):
                    await asyncio.sleep(0)
            writer.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await writer
            with self.assertRaisesRegex(RuntimeError, "active or uncertain"):
                async with self.saver.hold_frozen_store():
                    pass
        finally:
            self.saver.lock.release()
            await self.saver.drain("other")
        async with self.saver.hold_frozen_store() as proof:
            await proof.backup_to(self.root / "queued.sqlite3")

    async def test_uncertain_original_write_refuses_backup(self):
        async def broken():
            raise sqlite3.OperationalError("original write error")
        with self.assertRaises(sqlite3.OperationalError):
            await self.saver._write("other", broken)
        await self.saver.drain("other")
        with self.assertRaisesRegex(RuntimeError, "active or uncertain"):
            async with self.saver.hold_frozen_store():
                pass

    async def test_existing_and_relative_targets_are_never_overwritten(self):
        target = self.root / "existing.sqlite3"
        target.write_bytes(b"user bytes")
        async with self.saver.hold_frozen_store() as proof:
            with self.assertRaisesRegex(CheckpointBackupError, "TARGET_IO_FAILED"):
                await proof.backup_to(target)
            self.assertEqual(target.read_bytes(), b"user bytes")
            with self.assertRaises(ValueError):
                await proof.backup_to(Path("relative.sqlite3"))
            with self.assertRaisesRegex(CheckpointBackupError, "TARGET_IO_FAILED"):
                await proof.backup_to(self.path)
            sidecar = self.root / "sidecar.sqlite3-wal"
            sidecar.write_bytes(b"existing WAL")
            with self.assertRaisesRegex(CheckpointBackupError, "TARGET_IO_FAILED"):
                await proof.backup_to(self.root / "sidecar.sqlite3")
            self.assertEqual(sidecar.read_bytes(), b"existing WAL")
            self.assertFalse((self.root / "sidecar.sqlite3").exists())
            proof.require_held()
            await proof.backup_to(self.root / "new.sqlite3")

    async def test_actual_queued_backup_survives_repeated_cancellation_and_exit(self):
        config = await self.saver.aput(self.config(), empty_checkpoint(), {}, {})
        entered, release = threading.Event(), threading.Event()
        original = self.saver.conn.backup
        def block_sql(*args):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Test SQL queue release timed out")

        async def observed(*args, **kwargs):
            production_progress = kwargs.pop("progress")
            def progress(*args):
                block_sql(*args)
                production_progress(*args)
            return await original(*args, **kwargs, progress=progress)

        async with self.saver.hold_frozen_store() as proof:
            with patch.object(self.saver.conn, "backup", side_effect=observed):
                copier = asyncio.create_task(proof.backup_to(self.root / "cancelled.sqlite3"))
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                    copier.cancel()
                    await asyncio.sleep(0)
                    copier.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(copier.done())
                    with self.assertRaisesRegex(RuntimeError, "frozen"):
                        self.saver.acquire_driver("other")
                    with self.assertRaisesRegex(RuntimeError, "frozen"):
                        await self.saver.close()
                    proof.require_held()
                finally:
                    release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await copier
                proof.require_held()
        with closing(sqlite3.connect(self.root / "cancelled.sqlite3")) as connection:
            self.assertEqual(connection.execute("SELECT checkpoint_id FROM checkpoints").fetchone()[0], config["configurable"]["checkpoint_id"])

    async def test_hold_exit_joins_detached_copy_before_reopening_any_writer(self):
        entered, release = asyncio.Event(), asyncio.Event()
        original = self.saver.conn.backup
        copier = None

        async def delayed(*args, **kwargs):
            entered.set()
            await release.wait()
            return await original(*args, **kwargs)

        async def holder():
            nonlocal copier
            async with self.saver.hold_frozen_store() as proof:
                copier = asyncio.create_task(proof.backup_to(self.root / "detached.sqlite3"))
                await entered.wait()

        with patch.object(self.saver.conn, "backup", side_effect=delayed):
            task = asyncio.create_task(holder())
            try:
                await asyncio.wait_for(entered.wait(), 2)
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
                with self.assertRaisesRegex(RuntimeError, "frozen"):
                    self.saver.acquire_driver("new")
                with self.assertRaisesRegex(RuntimeError, "frozen"):
                    await self.saver.close()
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await asyncio.gather(copier, return_exceptions=True)
        self.saver.acquire_driver("new")
        self.saver.release_driver("new")
        with closing(sqlite3.connect(self.root / "detached.sqlite3")) as connection:
            self.assertEqual(connection.execute("PRAGMA quick_check").fetchone(), ("ok",))

    async def test_unknown_layout_and_lost_lease_refuse(self):
        await self.saver.conn.execute("CREATE TABLE unexpected (value TEXT)")
        await self.saver.conn.commit()
        with self.assertRaisesRegex(RuntimeError, "Unsupported"):
            async with self.saver.hold_frozen_store():
                pass
        await self.saver.conn.execute("DROP TABLE unexpected")
        await self.saver.conn.commit()
        with patch.object(self.saver._lease, "require_held", side_effect=CheckpointStoreInUse("lease lost")):
            with self.assertRaisesRegex(CheckpointStoreInUse, "lease lost"):
                async with self.saver.hold_frozen_store():
                    pass
        async with self.saver.hold_frozen_store() as proof:
            proof.require_held()

    async def test_cancelled_entry_joins_original_sql_check_before_reopening_gate(self):
        entered, release = threading.Event(), threading.Event()

        def block_sql():
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Test SQL release timed out")

        async def freeze():
            async with self.saver.hold_frozen_store():
                self.fail("Cancelled caller must not receive a freeze proof")

        blocker = asyncio.create_task(self.saver.conn._execute(block_sql))
        self.assertTrue(await asyncio.to_thread(entered.wait, 2))
        caller = asyncio.create_task(freeze())
        try:
            async with asyncio.timeout(2):
                while self.saver._freeze is None:
                    await asyncio.sleep(0)
            caller.cancel()
            await asyncio.sleep(0)
            caller.cancel()
            await asyncio.sleep(0)
            self.assertFalse(caller.done())
            with self.assertRaisesRegex(RuntimeError, "frozen"):
                self.saver.acquire_driver("new")
            with self.assertRaisesRegex(RuntimeError, "frozen"):
                await self.saver.close()
        finally:
            release.set()
        await blocker
        with self.assertRaises(asyncio.CancelledError):
            await caller
        self.saver.acquire_driver("new")
        self.saver.release_driver("new")

    async def test_copy_failure_closes_actual_target_and_cannot_become_success(self):
        target = self.root / "failed.sqlite3"
        with patch.object(self.saver.conn, "backup", side_effect=sqlite3.OperationalError("copy failed")):
            with self.assertRaisesRegex(CheckpointBackupError, "COPY_FAILED"):
                async with self.saver.hold_frozen_store() as proof:
                    await proof.backup_to(target)
        self.assertFalse(self.saver._backups)
        target.unlink()
        async with self.saver.hold_frozen_store() as proof:
            await proof.backup_to(target)
        with closing(sqlite3.connect(target)) as copied:
            self.assertEqual(copied.execute("PRAGMA quick_check").fetchone(), ("ok",))

    async def test_live_proof_rechecks_lease_and_owning_loop(self):
        async with self.saver.hold_frozen_store() as proof:
            async def foreign_loop():
                proof.require_held()
            with self.assertRaisesRegex(RuntimeError, "owning event loop"):
                await asyncio.to_thread(asyncio.run, foreign_loop())
            with patch.object(self.saver._lease, "require_held", side_effect=CheckpointStoreInUse("lease lost")):
                with self.assertRaises(CheckpointStoreInUse):
                    proof.require_held()
                with self.assertRaises(CheckpointStoreInUse):
                    await proof.backup_to(self.root / "lost.sqlite3")
            self.assertFalse((self.root / "lost.sqlite3").exists())
            proof.require_held()

    async def test_normal_context_exit_rechecks_actual_lease_after_copy(self):
        with self.assertRaisesRegex(CheckpointStoreInUse, "lease is not held"):
            async with self.saver.hold_frozen_store() as proof:
                await proof.backup_to(self.root / "before-loss.sqlite3")
                self.saver._lease.file.close()
        with self.assertRaises(CheckpointStoreInUse):
            proof.require_held()
        with self.assertRaises(CheckpointStoreInUse):
            self.saver.acquire_driver("new")


if __name__ == "__main__":
    unittest.main()
