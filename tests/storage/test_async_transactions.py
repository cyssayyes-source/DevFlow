"""Cooperative BEGIN preserves real SQLite ownership, failures and freeze fences."""

import asyncio
from contextlib import asynccontextmanager, closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.write_barrier import WriteBarrierError


class AsyncTransactionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = SqliteDatabase(Path(temporary.name) / "business.sqlite3", busy_timeout_ms=60)
        with closing(sqlite3.connect(self.db.path)) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("CREATE TABLE writes (value TEXT NOT NULL UNIQUE)")
            connection.commit()

    @asynccontextmanager
    async def local_writer(self, *, committed=False):
        entered, release = threading.Event(), threading.Event()

        def write():
            with self.db.transaction() as tx:
                tx.execute("INSERT INTO writes VALUES ('original')")
                if committed:
                    tx.commit()
                entered.set()
                if not release.wait(10):
                    raise AssertionError("Original writer was not released")
                if not committed:
                    tx.commit()

        worker = asyncio.create_task(asyncio.to_thread(write))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))
            yield
        finally:
            release.set()
            await worker

    def values(self):
        with self.db.snapshot() as connection:
            return [row[0] for row in connection.execute("SELECT value FROM writes ORDER BY value")]

    def traced_connect(self, database, queued, connections):
        original = database._connect

        def connect():
            connection = original()
            connections.append((connection, threading.get_ident()))
            connection.set_trace_callback(lambda sql: queued.set() if sql == "BEGIN IMMEDIATE" else None)
            return connection

        return connect

    async def test_local_sibling_writer_outlasts_busy_bound_without_blocking_loop_or_replaying_body(self):
        sibling = SqliteDatabase(self.db.path, busy_timeout_ms=60)
        queued, connections, bodies = asyncio.Event(), [], []

        async def write():
            async with sibling.async_transaction() as tx:
                bodies.append(threading.get_ident())
                self.assertEqual(tx.execute("PRAGMA busy_timeout").fetchone()[0], 60)
                self.assertEqual(tx.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                tx.execute("INSERT INTO writes VALUES ('queued')")
                tx.commit()

        async with self.local_writer():
            with patch.object(sibling, "_connect", self.traced_connect(sibling, queued, connections)):
                task = asyncio.create_task(write())
                await asyncio.wait_for(queued.wait(), 2)
                await asyncio.sleep(0.15)
                self.assertFalse(task.done())
                self.assertEqual(bodies, [])
        await task
        self.assertEqual(bodies, [threading.get_ident()])
        self.assertEqual(len(connections), 1)
        self.assertEqual(connections[0][1], threading.get_ident())
        self.assertEqual(self.values(), ["original", "queued"])

    async def test_unregistered_writer_retains_busy_bound_and_original_error_code(self):
        connection = sqlite3.connect(self.db.path, isolation_level=None)
        try:
            connection.execute("BEGIN IMMEDIATE")
            started = asyncio.get_running_loop().time()
            with self.assertRaises(sqlite3.OperationalError) as caught:
                async with self.db.async_transaction():
                    self.fail("External writer still owns SQLite")
            elapsed = asyncio.get_running_loop().time() - started
            self.assertEqual(caught.exception.sqlite_errorcode & 0xFF, sqlite3.SQLITE_BUSY)
            self.assertGreaterEqual(elapsed, 0.05)
            self.assertLess(elapsed, 1)
        finally:
            connection.close()
        with self.db.write_barrier.hold() as proof:
            proof.require_held()

    async def test_same_thread_nested_writer_is_bounded(self):
        with self.db.transaction() as original:
            original.execute("INSERT INTO writes VALUES ('outer')")
            with self.assertRaises(sqlite3.OperationalError) as caught:
                async with self.db.async_transaction():
                    self.fail("A nested writer cannot await its own thread")
            self.assertEqual(caught.exception.sqlite_errorcode & 0xFF, sqlite3.SQLITE_BUSY)
            original.commit()
        self.assertEqual(self.values(), ["outer"])

    async def test_committed_local_connection_cannot_exempt_an_external_writer_from_busy_bound(self):
        async def acquire():
            async with self.db.async_transaction():
                self.fail("External writer still owns SQLite")

        async with self.local_writer(committed=True):
            with closing(sqlite3.connect(self.db.path, isolation_level=None)) as external:
                external.execute("BEGIN IMMEDIATE")
                with self.assertRaises(sqlite3.OperationalError) as caught:
                    await asyncio.wait_for(acquire(), 0.5)
                self.assertEqual(caught.exception.sqlite_errorcode & 0xFF, sqlite3.SQLITE_BUSY)
        with self.db.write_barrier.hold() as proof:
            proof.require_held()

    async def test_cancelled_queued_acquisition_closes_original_connection_and_releases_freeze_writer(self):
        sibling = SqliteDatabase(self.db.path, busy_timeout_ms=60)
        queued, connections = asyncio.Event(), []

        async def write():
            async with sibling.async_transaction():
                self.fail("Cancelled acquisition must not enter its body")

        async with self.local_writer():
            with patch.object(sibling, "_connect", self.traced_connect(sibling, queued, connections)):
                task = asyncio.create_task(write())
                await asyncio.wait_for(queued.wait(), 2)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            self.assertEqual(len(connections), 1)
            with self.assertRaises(sqlite3.ProgrammingError):
                connections[0][0].execute("SELECT 1")
        with self.db.write_barrier.hold() as proof:
            proof.require_held()
        self.assertEqual(self.values(), ["original"])

    async def test_pending_freeze_keeps_original_queued_writer_until_actual_exit(self):
        sibling = SqliteDatabase(self.db.path, busy_timeout_ms=60)
        queued, connections, frozen = asyncio.Event(), [], threading.Event()

        async def write():
            async with sibling.async_transaction() as tx:
                tx.execute("INSERT INTO writes VALUES ('queued')")
                tx.commit()

        def freeze():
            with self.db.write_barrier.hold(timeout=5) as proof:
                proof.require_held()
                frozen.set()

        def freeze_pending():
            with self.db.write_barrier._condition:
                return self.db.write_barrier._condition.wait_for(
                    lambda: self.db.write_barrier._freeze is not None, timeout=2)

        async with self.local_writer():
            with patch.object(sibling, "_connect", self.traced_connect(sibling, queued, connections)):
                writing = asyncio.create_task(write())
                await asyncio.wait_for(queued.wait(), 2)
                holding = asyncio.create_task(asyncio.to_thread(freeze))
                self.assertTrue(await asyncio.to_thread(freeze_pending))
                self.assertFalse(frozen.is_set())
                with self.assertRaises(WriteBarrierError):
                    with self.db.transaction():
                        self.fail("A late writer cannot enter a pending freeze")
        await writing
        await holding
        self.assertTrue(frozen.is_set())
        self.assertEqual(len(connections), 1)
        self.assertEqual(self.values(), ["original", "queued"])

    async def test_body_busy_error_is_not_retried_and_rolls_back(self):
        other_path = self.db.path.with_name("other.sqlite3")
        other = sqlite3.connect(other_path, isolation_level=None)
        other.execute("CREATE TABLE writes (value TEXT NOT NULL)")
        other.execute("BEGIN IMMEDIATE")
        bodies = []
        try:
            with self.assertRaises(sqlite3.OperationalError) as caught:
                async with self.db.async_transaction() as tx:
                    bodies.append("entered")
                    tx.execute("INSERT INTO writes VALUES ('rollback')")
                    tx.execute("ATTACH DATABASE ? AS other", (str(other_path),))
                    tx.execute("INSERT INTO other.writes VALUES ('blocked')")
            self.assertEqual(caught.exception.sqlite_errorcode & 0xFF, sqlite3.SQLITE_BUSY)
        finally:
            other.close()
        self.assertEqual(bodies, ["entered"])
        self.assertEqual(self.values(), [])
        with self.db.write_barrier.hold() as proof:
            proof.require_held()


if __name__ == "__main__":
    unittest.main()
