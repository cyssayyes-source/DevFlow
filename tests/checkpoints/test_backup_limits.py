"""Bounded actual SQLite copies preserve original work and source-fault priority."""

import asyncio
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from langgraph.checkpoint.base import empty_checkpoint

from devflow.infrastructure.checkpoints import backup
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.workspace_protection.checkpoint import CheckpointBackupError
from devflow.application.common.errors import StorageError
from tests.checkpoints import test_absence


class CheckpointBackupLimitTests(unittest.IsolatedAsyncioTestCase):
    config = staticmethod(test_absence.CheckpointAbsenceTests.config)

    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "checkpoints.sqlite3"
        self.target = self.root / "copy.sqlite3"
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.path))
        self.location = await self.saver.aput(self.config(), empty_checkpoint(), {}, {})
        self.elapsed = 0.0
        self.clock = SimpleNamespace(monotonic=lambda: time.monotonic() + self.elapsed)

    async def logical_size(self):
        async with self.saver.conn.execute("PRAGMA page_count") as cursor:
            count = (await cursor.fetchone())[0]
        async with self.saver.conn.execute("PRAGMA page_size") as cursor:
            size = (await cursor.fetchone())[0]
        return count * size

    def copied_ids(self):
        with closing(sqlite3.connect(self.target)) as copied:
            self.assertEqual(copied.execute("PRAGMA quick_check").fetchall(), [("ok",)])
            self.assertEqual(copied.execute("PRAGMA journal_mode").fetchone(), ("delete",))
            return copied.execute("SELECT checkpoint_id FROM checkpoints").fetchall()

    async def test_default_and_exact_logical_limit_copy_the_original_checkpoint(self):
        exact = await self.logical_size()
        async with self.saver.hold_frozen_store() as frozen:
            await frozen.backup_to(self.target)
            frozen.require_held()
            self.assertEqual(self.copied_ids(), [(self.location["configurable"]["checkpoint_id"],)])
            self.target = self.root / "exact.sqlite3"
            await frozen.backup_to(self.target, max_bytes=exact, timeout_seconds=10)
            frozen.require_held()
        self.assertEqual(self.target.stat().st_size, exact)
        self.assertEqual(self.copied_ids(), [(self.location["configurable"]["checkpoint_id"],)])

    async def test_committed_wal_logical_limit_refuses_before_destination_or_copy(self):
        await self.saver.conn.execute("PRAGMA wal_autocheckpoint=0")
        await self.saver.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        physical = self.path.stat().st_size
        payload = b"opaque-checkpoint-" * 65536
        await self.saver.conn.execute("UPDATE checkpoints SET checkpoint=?", (payload,))
        await self.saver.conn.commit()
        self.assertGreater(await self.logical_size(), physical)
        self.assertEqual(self.path.stat().st_size, physical)
        self.assertGreater(Path(str(self.path) + "-wal").stat().st_size, 0)
        async with self.saver.hold_frozen_store() as frozen:
            with patch.object(self.saver.conn, "backup", side_effect=AssertionError("Limit must precede copy")):
                with self.assertRaisesRegex(CheckpointBackupError, "CHECKPOINT_BACKUP_LIMIT"):
                    await frozen.backup_to(self.target, max_bytes=physical)
            frozen.require_held()
        self.assertFalse(self.target.exists())
        async with self.saver.conn.execute("SELECT checkpoint FROM checkpoints") as cursor:
            self.assertEqual((await cursor.fetchone())[0], payload)

    async def test_invalid_bounds_do_not_allocate_target_or_original_copy(self):
        async with self.saver.hold_frozen_store() as frozen:
            for value in (True, 0, -1, 1.5, 268435457, None):
                with self.subTest(max_bytes=value), self.assertRaises(ValueError):
                    await frozen.backup_to(self.target, max_bytes=value)
            for value in (True, 0, -1, 61, float("nan"), float("inf"), None):
                with self.subTest(timeout_seconds=value), self.assertRaises(ValueError):
                    await frozen.backup_to(self.target, timeout_seconds=value)
            frozen.require_held()
        self.assertFalse(self.target.exists())
        self.assertFalse(self.saver._backups)

    async def test_actual_backup_progress_enforces_deadline_and_closes_target(self):
        original = self.saver.conn.backup
        callbacks = []

        async def copied(*args, **kwargs):
            original_progress = kwargs.pop("progress")

            def progress(status, remaining, total):
                callbacks.append((status, remaining, total))
                self.elapsed = 31.0
                original_progress(status, remaining, total)

            return await original(*args, **kwargs, progress=progress)

        async with self.saver.hold_frozen_store() as frozen:
            with patch.object(backup, "time", self.clock), patch.object(self.saver.conn, "backup", side_effect=copied):
                with self.assertRaisesRegex(CheckpointBackupError, "CHECKPOINT_BACKUP_TIMEOUT"):
                    await frozen.backup_to(self.target)
            frozen.require_held()
        self.assertTrue(callbacks)
        self.assertTrue(self.target.exists())
        self.assertFalse(self.saver._backups)
        self.target.rename(self.root / "failed-stage.sqlite3")

    async def test_expiry_during_target_acquisition_closes_original_resources(self):
        original = backup.create_target
        acquired = []

        def create(path):
            resources = original(path)
            acquired.append(resources)
            self.elapsed = 31.0
            return resources

        async with self.saver.hold_frozen_store() as frozen:
            with patch.object(backup, "time", self.clock), patch.object(backup, "create_target", side_effect=create):
                with self.assertRaisesRegex(CheckpointBackupError, "TIMEOUT"):
                    await frozen.backup_to(self.target)
            frozen.require_held()
        self.assertEqual(len(acquired), 1)
        connection, descriptor = acquired[0]
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")
        with self.assertRaises(OSError):
            os.fstat(descriptor)
        self.target.rename(self.root / "expired-acquisition.sqlite3")

    async def test_progress_rechecks_logical_size_if_an_external_writer_bypasses_freeze(self):
        original = self.saver.conn.backup
        maximum = await self.logical_size()

        async def changed(*args, **kwargs):
            # An out-of-boundary writer cannot be authorized by the local freeze.
            with closing(sqlite3.connect(self.path)) as external:
                external.execute("UPDATE checkpoints SET checkpoint=?", (b"x" * 1048576,))
                external.commit()
            return await original(*args, **kwargs)

        async with self.saver.hold_frozen_store() as frozen:
            with patch.object(self.saver.conn, "backup", side_effect=changed):
                with self.assertRaisesRegex(CheckpointBackupError, "LIMIT"):
                    await frozen.backup_to(self.target, max_bytes=maximum)
            frozen.require_held()
        self.assertTrue(self.target.exists())
        self.assertFalse(self.saver._backups)

    async def test_time_in_the_actual_sqlite_queue_counts_toward_copy_deadline(self):
        entered, release = threading.Event(), threading.Event()

        def blocked():
            entered.set()
            if not release.wait(10):
                raise RuntimeError("Test SQLite queue release timed out")

        async with self.saver.hold_frozen_store() as frozen:
            blocker = asyncio.create_task(self.saver.conn._execute(blocked))
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            with patch.object(backup, "time", self.clock):
                copier = asyncio.create_task(frozen.backup_to(self.target, timeout_seconds=1))
                try:
                    async with asyncio.timeout(2):
                        while not self.saver._backups:
                            await asyncio.sleep(0)
                    await asyncio.sleep(0)
                    self.elapsed = 2.0
                    self.assertFalse(copier.done())
                    frozen.require_held()
                finally:
                    release.set()
                await blocker
                with self.assertRaisesRegex(CheckpointBackupError, "CHECKPOINT_BACKUP_TIMEOUT"):
                    await copier
            frozen.require_held()
        self.assertFalse(self.target.exists())
        self.assertFalse(self.saver._backups)

    async def test_cancelled_waiter_keeps_real_progress_worker_and_freeze_until_done(self):
        entered, release = threading.Event(), threading.Event()
        original = self.saver.conn.backup

        async def copied(*args, **kwargs):
            original_progress = kwargs.pop("progress")

            def progress(status, remaining, total):
                entered.set()
                if not release.wait(10):
                    raise RuntimeError("Test SQLite progress release timed out")
                original_progress(status, remaining, total)

            return await original(*args, **kwargs, progress=progress)

        async with self.saver.hold_frozen_store() as frozen:
            with patch.object(self.saver.conn, "backup", side_effect=copied):
                copier = asyncio.create_task(frozen.backup_to(self.target, max_bytes=await self.logical_size(), timeout_seconds=10))
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                    copier.cancel()
                    await asyncio.sleep(0)
                    copier.cancel()
                    await asyncio.sleep(0)
                    self.assertFalse(copier.done())
                    self.assertTrue(self.saver._backups)
                    frozen.require_held()
                    with self.assertRaisesRegex(RuntimeError, "frozen"):
                        self.saver.acquire_driver("new")
                    with self.assertRaisesRegex(RuntimeError, "frozen"):
                        await self.saver.close()
                finally:
                    release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await copier
            frozen.require_held()
        self.assertFalse(self.saver._backups)
        self.assertEqual(self.copied_ids(), [(self.location["configurable"]["checkpoint_id"],)])

    async def test_target_fsync_failure_is_export_error_and_source_stays_readable(self):
        async with self.saver.hold_frozen_store() as frozen:
            with patch.object(backup.os, "fsync", side_effect=OSError("destination flush failed")):
                with self.assertRaisesRegex(CheckpointBackupError, "CHECKPOINT_BACKUP_TARGET_IO_FAILED"):
                    await frozen.backup_to(self.target)
            frozen.require_held()
        self.assertIsNotNone(await self.saver.aget_tuple(self.location))
        self.target.rename(self.root / "flush-failed.sqlite3")

    async def test_confirmed_source_io_error_is_not_replaced_by_deadline(self):
        original = self.saver.conn.execute
        faults = []

        def execute(sql, parameters=None):
            if sql == "PRAGMA page_count":
                self.elapsed = 31.0
                faults.append(sql)
                error = sqlite3.OperationalError("original source disk I/O error")
                error.sqlite_errorcode = sqlite3.SQLITE_IOERR
                raise error
            return original(sql) if parameters is None else original(sql, parameters)

        async with self.saver.hold_frozen_store() as frozen:
            with patch.object(backup, "time", self.clock), patch.object(self.saver.conn, "execute", side_effect=execute):
                with self.assertRaises(StorageError):
                    await frozen.backup_to(self.target)
            frozen.require_held()
        self.assertEqual(faults, ["PRAGMA page_count"])
        self.assertFalse(self.target.exists())

    async def test_actual_source_sqlite_progress_interrupt_is_export_timeout(self):
        original = self.saver.conn.execute
        queries = []

        def execute(sql, parameters=None):
            if sql == "PRAGMA quick_check(1)":
                queries.append(sql)
                self.elapsed = 31.0
                sql = ("WITH RECURSIVE n(x) AS (VALUES(0) UNION ALL SELECT x+1 FROM n WHERE x<100000) "
                       "SELECT sum(x) FROM n")
            return original(sql) if parameters is None else original(sql, parameters)

        async with self.saver.hold_frozen_store() as frozen:
            with patch.object(backup, "time", self.clock), patch.object(self.saver.conn, "execute", side_effect=execute):
                with self.assertRaisesRegex(CheckpointBackupError, "TIMEOUT") as caught:
                    await frozen.backup_to(self.target)
            self.assertEqual(caught.exception.__cause__.sqlite_errorcode, sqlite3.SQLITE_INTERRUPT)
            frozen.require_held()
        self.assertEqual(queries, ["PRAGMA quick_check(1)"])
        self.assertFalse(self.target.exists())
        self.assertIsNotNone(await self.saver.aget_tuple(self.location))

    async def test_nonempty_temporary_and_attached_sources_are_refused(self):
        await self.saver.conn.execute("CREATE TEMP TABLE unexpected(value TEXT)")
        with self.assertRaisesRegex(StorageError, "temporary objects"):
            async with self.saver.hold_frozen_store():
                self.fail("An unsupported temporary schema cannot produce a freeze")
        await self.saver.conn.execute("DROP TABLE temp.unexpected")
        await self.saver.conn.execute("ATTACH DATABASE ':memory:' AS other")
        with self.assertRaisesRegex(StorageError, "bound store"):
            async with self.saver.hold_frozen_store():
                self.fail("An attached source cannot produce a freeze")
        await self.saver.conn.execute("DETACH DATABASE other")
        async with self.saver.hold_frozen_store() as frozen:
            await frozen.backup_to(self.target)
        self.assertEqual(self.copied_ids(), [(self.location["configurable"]["checkpoint_id"],)])

    async def test_target_close_failure_cannot_downgrade_confirmed_source_failure(self):
        original_copy = self.saver.conn.backup
        original_execute = self.saver.conn.execute
        original_close = backup.close_target
        copied, source_fault, closed = [], [], []

        async def copy(*args, **kwargs):
            await original_copy(*args, **kwargs)
            copied.append(True)

        def execute(sql, parameters=None):
            if copied and sql == "PRAGMA database_list":
                source_fault.append(True)
                error = sqlite3.OperationalError("confirmed source read failure")
                error.sqlite_errorcode = sqlite3.SQLITE_IOERR
                raise error
            return original_execute(sql) if parameters is None else original_execute(sql, parameters)

        def close(connection, descriptor):
            original_close(connection, descriptor)
            closed.append(True)
            raise OSError("destination cleanup failed after actual close")

        async with self.saver.hold_frozen_store() as frozen:
            with patch.object(self.saver.conn, "backup", side_effect=copy), \
                 patch.object(self.saver.conn, "execute", side_effect=execute), \
                 patch.object(backup, "close_target", side_effect=close):
                with self.assertRaises(StorageError):
                    await frozen.backup_to(self.target)
            frozen.require_held()
        self.assertEqual(copied, [True])
        self.assertEqual(source_fault, [True])
        self.assertEqual(closed, [True])
        self.assertFalse(self.saver._backups)
        self.target.rename(self.root / "source-failed.sqlite3")

    async def test_source_identity_fault_during_progress_precedes_timeout(self):
        original = self.saver.conn.backup
        alias = self.root / "source-alias.sqlite3"
        callbacks = []

        async def copy(*args, **kwargs):
            original_progress = kwargs.pop("progress")

            def progress(status, remaining, total):
                if not callbacks:
                    os.link(self.path, alias)
                    self.elapsed = 31.0
                    callbacks.append(True)
                original_progress(status, remaining, total)

            return await original(*args, **kwargs, progress=progress)

        async with self.saver.hold_frozen_store() as frozen:
            try:
                with patch.object(backup, "time", self.clock), patch.object(self.saver.conn, "backup", side_effect=copy):
                    with self.assertRaisesRegex(StorageError, "SOURCE_IDENTITY_CHANGED"):
                        await frozen.backup_to(self.target)
            finally:
                if alias.exists():
                    alias.unlink()
            frozen.require_held()
        self.assertEqual(callbacks, [True])
        self.assertTrue(self.target.exists())
        self.target.rename(self.root / "identity-failed.sqlite3")

    async def test_existing_target_and_sidecar_are_preserved_as_destination_errors(self):
        async with self.saver.hold_frozen_store() as frozen:
            for suffix in ("", "-wal", "-shm", "-journal"):
                occupied = Path(str(self.target) + suffix)
                occupied.write_bytes(b"existing bytes")
                try:
                    with self.subTest(suffix=suffix), self.assertRaises(CheckpointBackupError):
                        await frozen.backup_to(self.target)
                    self.assertEqual(occupied.read_bytes(), b"existing bytes")
                    if suffix:
                        self.assertFalse(self.target.exists())
                    frozen.require_held()
                finally:
                    occupied.unlink()


if __name__ == "__main__":
    unittest.main()
