from __future__ import annotations

import asyncio
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from devflow.infrastructure.checkpoints.layout import ReadOnlyPreflight
from devflow.infrastructure.checkpoints.sqlite import (
    CheckpointStoreInUse, _FAILED_INITIALIZATIONS, open_checkpoint_store,
)
from devflow.application.common.errors import StorageError


# Independent fixture for the pinned langgraph-checkpoint-sqlite 3.1.3 format.
_CHECKPOINTS = """CREATE TABLE checkpoints (
    thread_id TEXT NOT NULL, checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL, parent_checkpoint_id TEXT, type TEXT,
    checkpoint BLOB, metadata BLOB,
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id))"""
_WRITES = """CREATE TABLE writes (
    thread_id TEXT NOT NULL, checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL, task_id TEXT NOT NULL,
    task_path TEXT NOT NULL DEFAULT '', idx INTEGER NOT NULL,
    channel TEXT NOT NULL, type TEXT, value BLOB,
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx))"""


class CheckpointInitializationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "checkpoints.sqlite3"

    def _seed(self, *, compatible=True, statements=()):
        with closing(sqlite3.connect(self.path)) as connection:
            if compatible:
                connection.execute(_CHECKPOINTS)
                connection.execute(_WRITES)
            for sql in statements:
                connection.execute(sql)
            connection.commit()
            self.assertEqual(connection.execute("PRAGMA journal_mode=DELETE").fetchone(), ("delete",))

    def _snapshot(self):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
            schema = connection.execute(
                "SELECT type,name,tbl_name,rootpage,sql FROM sqlite_master ORDER BY type,name"
            ).fetchall()
            journal = connection.execute("PRAGMA journal_mode").fetchone()
            version = connection.execute("PRAGMA user_version").fetchone()
        return self.path.read_bytes(), schema, journal, version

    async def _assert_rejected_unchanged(self):
        before = self._snapshot()
        with self.assertRaises(StorageError):
            async with open_checkpoint_store(self.path):
                self.fail("Incompatible database was opened")
        self.assertEqual(self._snapshot(), before)
        for suffix in ("-wal", "-shm", "-journal"):
            self.assertFalse(Path(str(self.path) + suffix).exists(), suffix)

    async def _assert_lease_busy(self):
        with self.assertRaises(CheckpointStoreInUse):
            async with open_checkpoint_store(self.path):
                self.fail("Initializer released the lease before its connection closed")

    async def _open_cancelled(self):
        async with open_checkpoint_store(self.path):
            self.fail("Cancelled initializer yielded a live saver")

    @staticmethod
    async def _event(event):
        if not await asyncio.to_thread(event.wait, 3):
            raise AssertionError("SQLite test barrier was not reached")

    async def _cancel_while_held(self, caller):
        for _ in range(3):
            caller.cancel()
            await asyncio.sleep(0)
            self.assertFalse(caller.done())
            await self._assert_lease_busy()

    async def test_foreign_database_is_rejected_without_schema_bytes_or_wal_changes(self):
        self._seed(compatible=False, statements=(
            "CREATE TABLE customer_data (customer_id INTEGER PRIMARY KEY, secret BLOB NOT NULL)",
            "INSERT INTO customer_data VALUES (1, x'00ffdeadbeef')",
        ))
        await self._assert_rejected_unchanged()

    async def test_foreign_hot_journal_is_not_recovered_before_rejection(self):
        script = """
import os, sqlite3, sys
connection = sqlite3.connect(sys.argv[1])
connection.execute('PRAGMA journal_mode=DELETE')
connection.execute('PRAGMA cache_size=10')
connection.execute('CREATE TABLE customer_data (value BLOB)')
connection.executemany('INSERT INTO customer_data VALUES (?)', [(b'a' * 4096,)] * 256)
connection.commit()
connection.execute('BEGIN IMMEDIATE')
connection.execute('UPDATE customer_data SET value=?', (b'b' * 4096,))
os._exit(0)
"""
        await asyncio.to_thread(
            subprocess.run, [sys.executable, "-c", script, str(self.path)],
            check=True, capture_output=True, timeout=15,
        )
        journal = Path(str(self.path) + "-journal")
        before = self.path.read_bytes(), journal.read_bytes()
        self.assertEqual(before[1][:8], bytes.fromhex("d9d505f920a163d7"))
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as connection:
            with self.assertRaises(sqlite3.OperationalError) as raised:
                connection.execute("SELECT name FROM sqlite_master").fetchall()
        self.assertEqual(raised.exception.sqlite_errorcode, sqlite3.SQLITE_READONLY_ROLLBACK)
        with self.assertRaises(StorageError):
            async with open_checkpoint_store(self.path):
                self.fail("Foreign hot journal was recovered")
        self.assertEqual((self.path.read_bytes(), journal.read_bytes()), before)
        self.assertFalse(Path(str(self.path) + "-wal").exists())
        self.assertFalse(Path(str(self.path) + "-shm").exists())

    async def test_closed_foreign_wal_database_does_not_create_sidecars(self):
        self._seed(compatible=False, statements=("CREATE TABLE customer_data (value TEXT)",))
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
        await self._assert_rejected_unchanged()

    async def test_uncheckpointed_wal_layout_is_checked_without_touching_source_files(self):
        script = """
import os, sqlite3, sys
connection = sqlite3.connect(sys.argv[1])
connection.execute('PRAGMA journal_mode=WAL')
for statement in sys.argv[2:]:
    connection.execute(statement)
connection.commit()
os._exit(0)
"""
        for compatible in (False, True):
            with self.subTest(compatible=compatible):
                if self.path.exists():
                    for source in (self.path, Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm")):
                        if source.exists():
                            source.unlink()
                statements = (_CHECKPOINTS, _WRITES) if compatible else ("CREATE TABLE customer_data (value TEXT)",)
                await asyncio.to_thread(
                    subprocess.run, [sys.executable, "-c", script, str(self.path), *statements],
                    check=True, capture_output=True, timeout=15,
                )
                sources = (self.path, Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm"))
                before = {path: path.read_bytes() for path in sources if path.exists()}
                with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
                    self.assertEqual(connection.execute("SELECT name FROM sqlite_master").fetchall(), [])
                inspection = ReadOnlyPreflight(self.path)
                try:
                    if compatible:
                        await asyncio.to_thread(inspection.inspect)
                    else:
                        with self.assertRaises(StorageError):
                            await asyncio.to_thread(inspection.inspect)
                finally:
                    await asyncio.to_thread(inspection.close)
                self.assertEqual({path: path.read_bytes() for path in sources if path.exists()}, before)
                self.assertEqual(list(self.path.parent.glob(".checkpoint-preflight-*")), [])
                if compatible:
                    async with open_checkpoint_store(self.path) as saver:
                        self.assertTrue(saver.is_setup)
                else:
                    with self.assertRaises(StorageError):
                        async with open_checkpoint_store(self.path):
                            self.fail("Foreign WAL schema was opened")
                    self.assertEqual({path: path.read_bytes() for path in sources if path.exists()}, before)

    async def test_failed_preflight_close_keeps_actual_connection_and_lease(self):
        self._seed()

        class FailedClose(ReadOnlyPreflight):
            fail_close = True

            def close(inspection):
                if inspection.fail_close:
                    raise RuntimeError("injected close failure")
                super().close()

        previous = len(_FAILED_INITIALIZATIONS)
        try:
            with patch("devflow.infrastructure.checkpoints.sqlite.ReadOnlyPreflight", FailedClose):
                with self.assertRaisesRegex(RuntimeError, "injected close failure"):
                    async with open_checkpoint_store(self.path):
                        self.fail("Unclosed inspection was released")
            self.assertEqual(len(_FAILED_INITIALIZATIONS), previous + 1)
            lease, inspection = _FAILED_INITIALIZATIONS[-1]
            self.assertIsInstance(inspection, FailedClose)
            self.assertEqual(inspection.connection.execute("SELECT COUNT(*) FROM checkpoints").fetchone(), (0,))
            await self._assert_lease_busy()
        finally:
            for lease, inspection in _FAILED_INITIALIZATIONS[previous:]:
                inspection.fail_close = False
                await asyncio.to_thread(inspection.close)
                lease.close()
            del _FAILED_INITIALIZATIONS[previous:]
        async with open_checkpoint_store(self.path):
            pass

    async def test_cancelled_preflight_keeps_lease_until_actual_close(self):
        self._seed()
        closing_inspection, release_close = threading.Event(), threading.Event()

        class DelayedClose(ReadOnlyPreflight):
            def close(inspection):
                closing_inspection.set()
                if not release_close.wait(5):
                    raise RuntimeError("Preflight close barrier timed out")
                super().close()

        with patch("devflow.infrastructure.checkpoints.sqlite.ReadOnlyPreflight", DelayedClose):
            caller = asyncio.create_task(self._open_cancelled())
            try:
                await self._event(closing_inspection)
                await self._cancel_while_held(caller)
            finally:
                release_close.set()
                result = await asyncio.gather(caller, return_exceptions=True)
        self.assertIsInstance(result[0], asyncio.CancelledError)
        async with open_checkpoint_store(self.path):
            pass

    async def test_legacy_layout_without_task_path_is_not_migrated(self):
        self._seed(compatible=False, statements=(
            _CHECKPOINTS,
            _WRITES.replace("    task_path TEXT NOT NULL DEFAULT '', ", "    "),
        ))
        with closing(sqlite3.connect(self.path)) as connection:
            self.assertNotIn("task_path", [row[1] for row in connection.execute("PRAGMA table_info(writes)")])
        await self._assert_rejected_unchanged()

    async def test_partial_pinned_layout_is_not_completed(self):
        self._seed(compatible=False, statements=(_CHECKPOINTS,))
        await self._assert_rejected_unchanged()

    async def test_extra_table_view_index_or_trigger_is_rejected(self):
        extras = (
            "CREATE TABLE extra (value TEXT)",
            "CREATE VIEW extra AS SELECT thread_id FROM checkpoints",
            "CREATE INDEX extra ON checkpoints(thread_id)",
            "CREATE TRIGGER extra AFTER INSERT ON checkpoints BEGIN DELETE FROM writes; END",
        )
        for sql in extras:
            with self.subTest(sql=sql):
                if self.path.exists():
                    self.path.unlink()
                self._seed(statements=(sql,))
                await self._assert_rejected_unchanged()

    async def test_nonzero_user_version_is_rejected_even_for_empty_database(self):
        for compatible in (False, True):
            with self.subTest(compatible=compatible):
                if self.path.exists():
                    self.path.unlink()
                self._seed(compatible=compatible, statements=("PRAGMA user_version=1",))
                await self._assert_rejected_unchanged()

    async def test_foreign_application_id_is_rejected_even_for_empty_database(self):
        for compatible in (False, True):
            with self.subTest(compatible=compatible):
                if self.path.exists():
                    self.path.unlink()
                self._seed(compatible=compatible, statements=("PRAGMA application_id=42",))
                await self._assert_rejected_unchanged()

    async def test_unpinned_saver_package_is_rejected_before_any_database_change(self):
        self._seed()
        with patch("devflow.infrastructure.checkpoints.layout.version", return_value="3.1.2"):
            await self._assert_rejected_unchanged()

    async def test_new_and_existing_empty_database_initialize_both_tables(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                if self.path.exists():
                    self.path.unlink()
                if existing:
                    self._seed(compatible=False)
                async with open_checkpoint_store(self.path) as saver:
                    self.assertTrue(saver.is_setup)
                    self.assertEqual(Path(saver.store_path), self.path.resolve())
                    async with saver.conn.execute("PRAGMA journal_mode") as cursor:
                        self.assertEqual(tuple(await cursor.fetchone()), ("wal",))
                    async with saver.conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                    ) as cursor:
                        self.assertEqual(await cursor.fetchall(), [("checkpoints",), ("writes",)])
                async with open_checkpoint_store(self.path) as reopened:
                    self.assertTrue(reopened.is_setup)

    async def test_exact_layout_reopens_without_decoding_or_rewriting_opaque_payloads(self):
        self._seed()
        checkpoint, metadata, value = b"\x00\xffnot-a-checkpoint", b"\x80\x00not-json", b"\xff\x00not-msgpack"
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute(
                "INSERT INTO checkpoints VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("thread", "child:namespace", "original", None, "opaque", checkpoint, metadata),
            )
            connection.execute(
                "INSERT INTO writes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("thread", "other:namespace", "orphan", "task", "task-path", 0, "channel", "opaque", value),
            )
            connection.commit()
        for _ in range(2):
            async with open_checkpoint_store(self.path) as saver:
                with patch.object(saver.serde, "loads_typed", side_effect=AssertionError("Payload must stay opaque")):
                    await saver.setup()
                    async with saver.conn.execute("SELECT checkpoint,metadata FROM checkpoints") as cursor:
                        self.assertEqual(await cursor.fetchall(), [(checkpoint, metadata)])
                    async with saver.conn.execute("SELECT checkpoint_id,task_path,value FROM writes") as cursor:
                        self.assertEqual(await cursor.fetchall(), [("orphan", "task-path", value)])

    async def test_new_store_preserves_actual_pinned_sdk_schema_text(self):
        sdk_path = self.path.with_name("sdk.sqlite3")
        query = "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
        async with aiosqlite.connect(sdk_path) as connection:
            sdk = AsyncSqliteSaver(connection)
            await sdk.setup()
            async with connection.execute(query) as cursor:
                expected = await cursor.fetchall()
        async with open_checkpoint_store(self.path) as saver:
            async with saver.conn.execute(query) as cursor:
                self.assertEqual(await cursor.fetchall(), expected)

    async def test_second_table_creation_failure_rolls_back_and_allows_clean_retry(self):
        self._seed(compatible=False)
        created = []

        class DenyWrites(sqlite3.Connection):
            def __init__(connection, *args, **kwargs):
                super().__init__(*args, **kwargs)

                def authorize(action, first, second, database, origin):
                    if action == sqlite3.SQLITE_CREATE_TABLE:
                        created.append(first)
                        if first == "writes":
                            return sqlite3.SQLITE_DENY
                    return sqlite3.SQLITE_OK

                connection.set_authorizer(authorize)

        connect = aiosqlite.connect
        with patch("devflow.infrastructure.checkpoints.sqlite.aiosqlite.connect",
                   side_effect=lambda *args, **kwargs: connect(*args, **kwargs, factory=DenyWrites)):
            with self.assertRaises(StorageError):
                async with open_checkpoint_store(self.path):
                    self.fail("Denied table creation became successful initialization")
        self.assertEqual(created, ["checkpoints", "writes"])
        _, schema, journal, version = self._snapshot()
        self.assertEqual(schema, [])
        self.assertEqual(journal, ("delete",))
        self.assertEqual(version, (0,))
        async with open_checkpoint_store(self.path) as saver:
            self.assertTrue(saver.is_setup)

    async def test_layout_is_rechecked_under_writer_lock_before_creating_tables(self):
        self._seed(compatible=False)
        beginning, release_begin = threading.Event(), threading.Event()

        class DelayedBegin(sqlite3.Connection):
            def __init__(connection, *args, **kwargs):
                super().__init__(*args, **kwargs)

                def trace(sql):
                    if sql.strip().upper() == "BEGIN IMMEDIATE":
                        beginning.set()
                        if not release_begin.wait(5):
                            raise RuntimeError("BEGIN barrier timed out")

                connection.set_trace_callback(trace)

        connect = aiosqlite.connect

        async def open_store():
            async with open_checkpoint_store(self.path):
                self.fail("Preflight race admitted a foreign database")

        with patch("devflow.infrastructure.checkpoints.sqlite.aiosqlite.connect",
                   side_effect=lambda *args, **kwargs: connect(*args, **kwargs, factory=DelayedBegin)):
            caller = asyncio.create_task(open_store())
            try:
                await self._event(beginning)
                with closing(sqlite3.connect(self.path)) as writer:
                    writer.execute("CREATE TABLE customer_data (value BLOB)")
                    writer.execute("INSERT INTO customer_data VALUES (x'00ff')")
                    writer.commit()
                expected = self._snapshot()
            finally:
                release_begin.set()
                result = await asyncio.gather(caller, return_exceptions=True)
        self.assertIsInstance(result[0], StorageError)
        self.assertEqual(self._snapshot(), expected)

    async def test_cancelled_connect_joins_actual_connection_and_close_before_releasing_lease(self):
        connected, release_connect = threading.Event(), threading.Event()
        closing_connection, release_close, closed = threading.Event(), threading.Event(), threading.Event()

        class BlockedConnection(sqlite3.Connection):
            def __init__(connection, *args, **kwargs):
                super().__init__(*args, **kwargs)
                connected.set()
                if not release_connect.wait(5):
                    raise RuntimeError("Connect barrier timed out")

            def close(connection):
                closing_connection.set()
                if not release_close.wait(5):
                    raise RuntimeError("Close barrier timed out")
                super().close()
                closed.set()

        connect = aiosqlite.connect
        with patch("devflow.infrastructure.checkpoints.sqlite.aiosqlite.connect",
                   side_effect=lambda *args, **kwargs: connect(*args, **kwargs, factory=BlockedConnection)):
            caller = asyncio.create_task(self._open_cancelled())
            try:
                await self._event(connected)
                await self._cancel_while_held(caller)
                release_connect.set()
                await self._event(closing_connection)
                await self._cancel_while_held(caller)
                self.assertFalse(closed.is_set())
            finally:
                release_connect.set()
                release_close.set()
                result = await asyncio.gather(caller, return_exceptions=True)
            self.assertIsInstance(result[0], asyncio.CancelledError)
            self.assertTrue(closed.is_set())
        async with open_checkpoint_store(self.path):
            pass

    async def test_cancelled_initializer_waiting_on_real_sqlite_writer_keeps_lease_through_close(self):
        self._seed(compatible=False)
        beginning, closing_connection = threading.Event(), threading.Event()
        release_begin = threading.Event()
        release_close, closed = threading.Event(), threading.Event()

        class ObservedConnection(sqlite3.Connection):
            def __init__(connection, *args, **kwargs):
                super().__init__(*args, **kwargs)
                def trace(sql):
                    if sql.strip().upper() == "BEGIN IMMEDIATE":
                        beginning.set()
                        release_begin.wait(5)
                connection.set_trace_callback(trace)

            def close(connection):
                closing_connection.set()
                if not release_close.wait(5):
                    raise RuntimeError("Close barrier timed out")
                super().close()
                closed.set()

        connect = aiosqlite.connect
        blocker = sqlite3.connect(self.path)
        with patch("devflow.infrastructure.checkpoints.sqlite.aiosqlite.connect",
                   side_effect=lambda *args, **kwargs: connect(*args, **kwargs, factory=ObservedConnection)):
            caller = asyncio.create_task(self._open_cancelled())
            try:
                await self._event(beginning)
                blocker.execute("BEGIN IMMEDIATE")
                release_begin.set()
                await self._cancel_while_held(caller)
                self.assertEqual(blocker.execute("SELECT name FROM sqlite_master").fetchall(), [])
                blocker.rollback()
                await self._event(closing_connection)
                await self._cancel_while_held(caller)
                self.assertFalse(closed.is_set())
            finally:
                release_begin.set()
                blocker.rollback()
                blocker.close()
                release_close.set()
                result = await asyncio.gather(caller, return_exceptions=True)
            self.assertIsInstance(result[0], asyncio.CancelledError)
            self.assertTrue(closed.is_set())
        async with open_checkpoint_store(self.path) as saver:
            self.assertTrue(saver.is_setup)


if __name__ == "__main__":
    unittest.main()
