"""Real SQLite and artifact writers remain owned until a storage freeze is held."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.write_barrier import WriteBarrierError
from tests.storage.test_artifacts import Registry


class WriteBarrierTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = SqliteDatabase(self.root / "business.sqlite3")
        self.db.initialize()
        with self.db.transaction() as tx:
            tx.execute("CREATE TABLE barrier_test (value TEXT NOT NULL)")
            tx.commit()
        self.registry = Registry()
        artifacts = self.root / "artifacts"
        artifacts.mkdir()
        self.store = LocalArtifactStore(artifacts, self.registry)

    def write(self, value):
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO barrier_test VALUES (?)", (value,))
            tx.commit()

    def test_frozen_database_rejects_new_and_preconstructed_transactions_but_allows_snapshot(self):
        before = self.db.transaction()
        sibling = SqliteDatabase(self.root / "." / "business.sqlite3")
        self.assertIs(sibling.write_barrier, self.db.write_barrier)
        self.write("before")
        with self.db.write_barrier.hold() as frozen:
            frozen.require_held()
            for candidate in (before, sibling.transaction()):
                with self.assertRaisesRegex(WriteBarrierError, "STORAGE_WRITES_FROZEN"):
                    with candidate:
                        self.fail("frozen UoW entered")
            with self.assertRaisesRegex(WriteBarrierError, "STORAGE_WRITES_FROZEN"):
                sibling.initialize()
            with sibling.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT value FROM barrier_test").fetchone()[0], "before")
                with self.assertRaises(sqlite3.OperationalError):
                    connection.execute("DELETE FROM barrier_test")
        with self.assertRaisesRegex(WriteBarrierError, "STORAGE_FREEZE_NOT_HELD"):
            frozen.require_held()
        self.write("after")

    def test_waiting_freeze_blocks_new_writer_and_waits_for_original_uow_exit(self):
        entered, release, frozen, finish = (threading.Event() for _ in range(4))

        def write():
            with self.db.transaction() as tx:
                tx.execute("INSERT INTO barrier_test VALUES ('original')")
                entered.set()
                self.assertTrue(release.wait(5))
                tx.commit()

        def freeze():
            with self.db.write_barrier.hold(timeout=5) as proof:
                proof.require_held()
                frozen.set()
                self.assertTrue(finish.wait(5))

        with ThreadPoolExecutor(max_workers=2) as pool:
            writing = pool.submit(write)
            self.assertTrue(entered.wait(5))
            holding = pool.submit(freeze)
            try:
                with self.db.write_barrier._condition:
                    self.assertTrue(self.db.write_barrier._condition.wait_for(
                        lambda: self.db.write_barrier._freeze is not None, timeout=5))
                self.assertFalse(frozen.is_set())
                with self.assertRaisesRegex(WriteBarrierError, "STORAGE_WRITES_FROZEN"):
                    self.write("forbidden")
                release.set()
                self.assertTrue(frozen.wait(5))
            finally:
                release.set()
                finish.set()
            writing.result(5)
            holding.result(5)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT value FROM barrier_test").fetchall()[0][0], "original")

    def test_timeout_and_failed_writer_release_only_their_original_hold(self):
        entered, release = threading.Event(), threading.Event()

        def failing_writer():
            with self.db.transaction() as tx:
                tx.execute("INSERT INTO barrier_test VALUES ('rollback')")
                entered.set()
                self.assertTrue(release.wait(5))
                raise ValueError("original failure")

        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(failing_writer)
            self.assertTrue(entered.wait(5))
            try:
                with self.assertRaisesRegex(WriteBarrierError, "STORAGE_FREEZE_TIMEOUT"):
                    with self.db.write_barrier.hold(timeout=0.01):
                        self.fail("active writer cannot be frozen")
            finally:
                release.set()
            with self.assertRaisesRegex(ValueError, "original failure"):
                task.result(5)
        with self.db.write_barrier.hold() as proof:
            proof.require_held()
            with self.assertRaisesRegex(WriteBarrierError, "STORAGE_FREEZE_CONFLICT"):
                with self.db.write_barrier.hold():
                    self.fail("cannot replace an existing hold")
            proof.require_held()
        self.write("next")
        with self.db.snapshot() as connection:
            self.assertEqual([row[0] for row in connection.execute("SELECT value FROM barrier_test")], ["next"])

    def test_connection_failure_and_reentrant_freeze_do_not_leak_writer_ownership(self):
        with patch.object(self.db, "_connect", side_effect=sqlite3.OperationalError("connect failed")):
            with self.assertRaisesRegex(sqlite3.OperationalError, "connect failed"):
                with self.db.transaction():
                    pass
        with self.db.write_barrier.hold() as proof:
            proof.require_held()
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(WriteBarrierError, "STORAGE_FREEZE_CONFLICT"):
                with self.db.write_barrier.hold():
                    pass
            tx.execute("INSERT INTO barrier_test VALUES ('valid')")
            tx.commit()

    def test_artifact_hold_covers_raw_projection_and_catalog_publication(self):
        source = self.store.publish_raw("run", b"original")
        self.registry.register(source)
        catalog = type("Catalog", (), {"get_catalog_artifact": lambda self, value: None})()
        sibling = LocalArtifactStore(self.root / "artifacts", self.registry, catalog_registry=catalog)
        self.assertIs(sibling.write_barrier, self.store.write_barrier)
        with self.store.write_barrier.hold() as proof:
            proof.require_held()
            for publish in (lambda: sibling.publish_raw("run", b"new"),
                            lambda: sibling.publish_projection("run", b"display", projection_rule_version=1,
                                source_artifact_id=source.reference.artifact_id),
                            lambda: sibling.publish_catalog_raw("catalog", b"definition")):
                with self.assertRaisesRegex(WriteBarrierError, "STORAGE_WRITES_FROZEN"):
                    publish()
            self.assertEqual(sibling.read_internal(source.reference, run_id="run"), b"original")
            self.assertEqual(len(list((self.root / "artifacts").iterdir())), 1)
        sibling.publish_raw("run", b"after")

    def test_artifact_publication_is_included_until_validation_and_cleanup_complete(self):
        entered, release = threading.Event(), threading.Event()
        original = self.store._read_verified

        def delayed(reference):
            entered.set()
            self.assertTrue(release.wait(5))
            return original(reference)

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(self.store, "_read_verified", delayed):
            task = pool.submit(self.store.publish_raw, "run", b"complete")
            self.assertTrue(entered.wait(5))
            try:
                with self.assertRaisesRegex(WriteBarrierError, "STORAGE_FREEZE_TIMEOUT"):
                    with self.store.write_barrier.hold(timeout=0.01):
                        pass
            finally:
                release.set()
            record = task.result(5)
        self.registry.register(record)
        with self.store.write_barrier.hold() as proof:
            proof.require_held()
            self.assertEqual(self.store.read_internal(record.reference, run_id="run"), b"complete")

    def test_uninitialized_database_freeze_does_not_create_a_file(self):
        database = SqliteDatabase(self.root / "absent.sqlite3")
        with database.write_barrier.hold():
            with self.assertRaises(WriteBarrierError):
                database.initialize()
            with self.assertRaises(WriteBarrierError):
                with database.transaction():
                    pass
            with self.assertRaises(sqlite3.OperationalError):
                with database.snapshot():
                    pass
        self.assertFalse(database.path.exists())

    def test_failed_foreign_thread_close_keeps_original_connection_counted(self):
        tx = self.db.transaction()
        tx.__enter__()
        tx.execute("INSERT INTO barrier_test VALUES ('uncommitted')")

        def freeze():
            with self.db.write_barrier.hold(timeout=0.01):
                self.fail("original connection is still open")

        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                with self.assertRaises(sqlite3.ProgrammingError):
                    pool.submit(tx.__exit__, None, None, None).result(5)
                with self.assertRaisesRegex(WriteBarrierError, "STORAGE_FREEZE_TIMEOUT"):
                    pool.submit(freeze).result(5)
        finally:
            tx.__exit__(None, None, None)
        with self.db.write_barrier.hold() as proof:
            proof.require_held()
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM barrier_test").fetchone()[0], 0)

    def test_writer_queued_on_sqlite_begin_remains_counted_after_first_commit(self):
        sibling = SqliteDatabase(self.db.path)
        connect = sibling._connect
        queued, entered, release, frozen = (threading.Event() for _ in range(4))

        def connecting():
            connection = connect()
            connection.set_trace_callback(lambda sql: queued.set() if sql == "BEGIN IMMEDIATE" else None)
            return connection

        def writer():
            with sibling.transaction() as tx:
                entered.set()
                self.assertTrue(release.wait(5))
                tx.execute("INSERT INTO barrier_test VALUES ('second')")
                tx.commit()

        def freeze():
            with self.db.write_barrier.hold(timeout=5) as proof:
                proof.require_held()
                frozen.set()

        with ThreadPoolExecutor(max_workers=2) as pool, patch.object(sibling, "_connect", connecting):
            try:
                with self.db.transaction() as tx:
                    tx.execute("INSERT INTO barrier_test VALUES ('first')")
                    pending = pool.submit(writer)
                    self.assertTrue(queued.wait(5))
                    holding = pool.submit(freeze)
                    with self.db.write_barrier._condition:
                        self.assertTrue(self.db.write_barrier._condition.wait_for(
                            lambda: self.db.write_barrier._freeze is not None, timeout=5))
                    tx.commit()
                self.assertTrue(entered.wait(5))
                self.assertFalse(frozen.is_set())
                with self.assertRaisesRegex(WriteBarrierError, "STORAGE_WRITES_FROZEN"):
                    self.write("late")
            finally:
                release.set()
            pending.result(5)
            holding.result(5)
        self.assertTrue(frozen.is_set())
