"""Bounded connection reuse keeps each committed catalog query independent."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase


class ReadSessionTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.db = SqliteDatabase(Path(directory) / "business.sqlite3")
        self.db.initialize()
        with self.db.transaction() as tx:
            tx.execute("CREATE TABLE read_probe (value INTEGER)")
            tx.execute("INSERT INTO read_probe VALUES (1), (2)")
            tx.commit()
        self.connections = []
        connect = self.db._connect

        def tracked(*, readonly=False):
            connection = connect(readonly=readonly)
            if readonly:
                self.connections.append(connection)
            return connection

        self.enterContext(patch.object(self.db, "_connect", tracked))

    def read(self):
        return self.db.read_one("SELECT max(value) FROM read_probe")[0]

    def assert_closed(self, connection):
        with self.assertRaises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")

    def test_reuse_has_fresh_committed_visibility_and_full_readonly_settings(self):
        with self.db.read_session():
            self.assertEqual(self.read(), 2)
            for pragma, expected in (("synchronous", 2), ("query_only", 1), ("foreign_keys", 1),
                                     ("journal_mode", "wal"), ("busy_timeout", 5000)):
                self.assertEqual(self.db.read_one("PRAGMA " + pragma)[0], expected)
            with self.db.transaction() as tx:
                tx.execute("INSERT INTO read_probe VALUES (3)")
                self.assertEqual(self.read(), 2)
                tx.commit()
            self.assertEqual(self.read(), 3)
            self.assertIsNone(self.db.read_one("SELECT value FROM read_probe WHERE value=100"))
            self.assertEqual(len(self.connections), 1)
            self.assertFalse(self.connections[0].in_transaction)
        self.assert_closed(self.connections[0])

    def test_partial_result_does_not_pin_old_snapshot_and_writes_are_refused(self):
        with self.db.read_session():
            self.assertEqual(self.db.read_one("SELECT value FROM read_probe ORDER BY value")[0], 1)
            with self.db.transaction() as tx:
                tx.execute("INSERT INTO read_probe VALUES (4)")
                tx.commit()
            self.assertEqual(self.read(), 4)
            with self.assertRaises(sqlite3.OperationalError):
                self.db.read_one("DELETE FROM read_probe")
            self.assert_closed(self.connections[0])
            self.assertEqual(self.read(), 4)
            self.assertEqual(len(self.connections), 2)

    def test_nested_scope_retains_outer_connection_but_not_after_outer_failure(self):
        with self.assertRaisesRegex(ValueError, "abort"), self.db.read_session():
            self.read()
            with self.db.read_session():
                self.read()
            self.assertEqual(len(self.connections), 1)
            self.assertFalse(self.connections[0].in_transaction)
            raise ValueError("abort")
        self.assert_closed(self.connections[0])
        self.read()
        self.read()
        self.assertEqual(len(self.connections), 3)
        for connection in self.connections:
            self.assert_closed(connection)

    def test_failed_query_is_closed_and_never_reused(self):
        with self.db.read_session():
            self.read()
            with self.assertRaises(sqlite3.OperationalError):
                self.db.read_one("SELECT * FROM missing_catalog")
            self.assert_closed(self.connections[0])
            self.assertEqual(self.read(), 2)
            self.assertEqual(len(self.connections), 2)
        self.assert_closed(self.connections[1])

    def test_copied_context_cannot_reuse_connection_on_another_thread_or_after_close(self):
        with self.db.read_session():
            self.read()
            context = copy_context()
            with ThreadPoolExecutor(max_workers=1) as executor:
                self.assertEqual(executor.submit(context.run, self.read).result(timeout=5), 2)
            self.assertEqual(self.read(), 2)
            self.assertEqual(len(self.connections), 2)
        self.assertEqual(context.run(self.read), 2)
        self.assertEqual(len(self.connections), 3)
        self.assert_closed(self.connections[0])
        self.assert_closed(self.connections[2])

    def test_snapshot_keeps_independent_connection_and_visibility(self):
        with self.db.read_session():
            self.read()
            with self.db.snapshot() as snapshot:
                self.assertEqual(snapshot.execute("SELECT max(value) FROM read_probe").fetchone()[0], 2)
                with self.db.transaction() as tx:
                    tx.execute("INSERT INTO read_probe VALUES (5)")
                    tx.commit()
                self.assertEqual(self.read(), 5)
                self.assertEqual(snapshot.execute("SELECT max(value) FROM read_probe").fetchone()[0], 2)
            self.assert_closed(snapshot)

    def test_cursor_rollback_and_connection_close_failures_propagate_and_discard(self):
        class FailedCursor(sqlite3.Cursor):
            def fetchone(self):
                if self.connection.failure == "fetch":
                    raise sqlite3.OperationalError("injected fetch failure")
                return super().fetchone()

            def close(self):
                super().close()
                if self.connection.failure == "cursor":
                    raise sqlite3.OperationalError("injected cursor failure")

        class FailedConnection(sqlite3.Connection):
            failure = None
            closed = False

            def execute(self, sql, parameters=()):
                return self.cursor(factory=FailedCursor).execute(sql, parameters)

            def rollback(self):
                super().rollback()
                if self.failure == "rollback":
                    raise sqlite3.OperationalError("injected rollback failure")

            def close(self):
                super().close()
                self.closed = True
                if self.failure == "connection":
                    raise sqlite3.OperationalError("injected connection failure")

        for failure in ("fetch", "cursor", "rollback", "connection"):
            with self.subTest(failure=failure):
                connection = sqlite3.connect(self.db.path.as_uri() + "?mode=ro", uri=True,
                    isolation_level=None, factory=FailedConnection)
                connection.row_factory = sqlite3.Row
                with self.assertRaisesRegex(sqlite3.OperationalError, "injected " + failure), \
                        patch.object(self.db, "_connect", return_value=connection), self.db.read_session():
                    self.read()
                    connection.failure = failure
                    self.read()
                self.assertTrue(connection.closed)
                self.assert_closed(connection)
                self.assertEqual(self.read(), 2)


if __name__ == "__main__":
    unittest.main()
