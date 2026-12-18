"""Startup connection reuse preserves independent durable write transactions."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.errors import StorageError


class WriteSessionTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.db = SqliteDatabase(Path(directory) / "business.sqlite3")
        self.db.initialize()
        with self.db.transaction() as tx:
            tx.execute("CREATE TABLE write_probe (value INTEGER UNIQUE)")
            tx.commit()
        self.connections = []
        connect = self.db._connect

        def tracked(*, readonly=False):
            connection = connect(readonly=readonly)
            if not readonly:
                self.connections.append(connection)
            return connection

        self.enterContext(patch.object(self.db, "_connect", tracked))

    def write(self, value):
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO write_probe VALUES (?)", (value,))
            tx.commit()

    def values(self):
        with self.db.snapshot() as reader:
            return [row[0] for row in reader.execute("SELECT value FROM write_probe ORDER BY value")]

    def assert_closed(self, connection):
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")

    def test_reuse_preserves_commits_rollback_and_full_settings(self):
        with self.db.write_session():
            self.write(1)
            self.assertEqual(self.values(), [1])
            with self.db.transaction() as tx:
                for pragma, expected in (("synchronous", 2), ("foreign_keys", 1),
                                         ("journal_mode", "wal"), ("busy_timeout", 5000)):
                    self.assertEqual(tx.execute("PRAGMA " + pragma).fetchone()[0], expected)
                tx.execute("INSERT INTO write_probe VALUES (2)")
                self.assertEqual(self.values(), [1])
            self.write(3)
            self.assertEqual(self.values(), [1, 3])
            self.assertEqual(len(self.connections), 1)
            self.assertFalse(self.connections[0].in_transaction)
            with self.assertRaises(StorageError):
                tx.execute("INSERT INTO write_probe VALUES (4)")
        self.assert_closed(self.connections[0])
        self.write(5)
        self.assertEqual(len(self.connections), 2)
        self.assert_closed(self.connections[1])

    def test_failed_transaction_is_discarded_and_never_commits_partial_writes(self):
        with self.db.write_session():
            self.write(1)
            with self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
                tx.execute("INSERT INTO write_probe VALUES (2)")
                tx.execute("INSERT INTO write_probe VALUES (1)")
            self.assert_closed(self.connections[0])
            self.write(3)
            self.assertEqual(self.values(), [1, 3])
            self.assertEqual(len(self.connections), 2)
        self.assert_closed(self.connections[1])

    def test_nested_scope_and_copied_context_do_not_outlive_original_owner(self):
        with self.assertRaisesRegex(ValueError, "abort"), self.db.write_session():
            self.write(1)
            with self.db.write_session():
                self.write(2)
            context = copy_context()
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(context.run, self.write, 3).result(timeout=5)
            self.assertEqual(len(self.connections), 2)
            self.assert_closed(self.connections[1])
            deferred = self.db.transaction()
            raise ValueError("abort")
        self.assert_closed(self.connections[0])
        with deferred as tx:
            tx.execute("INSERT INTO write_probe VALUES (4)")
            tx.commit()
        context.run(self.write, 5)
        self.assertEqual(self.values(), [1, 2, 3, 4, 5])
        self.assertEqual(len(self.connections), 4)
        for connection in self.connections:
            self.assert_closed(connection)

    def test_retained_cursor_forces_connection_close_instead_of_reuse(self):
        with self.db.write_session():
            self.write(1)
            with self.db.transaction() as tx:
                cursor = tx.execute("SELECT value FROM write_probe UNION ALL SELECT 2")
                self.assertEqual(cursor.fetchone()[0], 1)
                tx.commit()
            self.assert_closed(self.connections[0])
            with self.assertRaises(StorageError):
                cursor.fetchone()
            self.write(3)
            self.assertEqual(len(self.connections), 2)
            self.assertEqual(self.values(), [1, 3])

    def test_commit_rollback_and_close_errors_propagate_without_reuse(self):
        class FailingConnection(sqlite3.Connection):
            failure = None
            closed = False

            def commit(self):
                if self.failure == "commit":
                    raise sqlite3.OperationalError("injected commit")
                super().commit()

            def rollback(self):
                super().rollback()
                if self.failure == "rollback":
                    raise sqlite3.OperationalError("injected rollback")

            def close(self):
                super().close()
                self.closed = True
                if self.failure == "close":
                    raise sqlite3.OperationalError("injected close")

        for failure in ("commit", "rollback", "close"):
            with self.subTest(failure=failure):
                connection = sqlite3.connect(self.db.path, isolation_level=None, factory=FailingConnection)
                with self.assertRaisesRegex(sqlite3.OperationalError, "injected " + failure), \
                        patch.object(self.db, "_connect", return_value=connection), self.db.write_session():
                    with self.db.transaction() as tx:
                        tx.execute("INSERT INTO write_probe VALUES (99)")
                        connection.failure = failure
                        if failure == "commit":
                            tx.commit()
                self.assertTrue(connection.closed)
                self.assert_closed(connection)
                self.assertEqual(self.values(), [])
