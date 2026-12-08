"""Successors add their own immutable representation without rewriting v43."""

import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase
from tests.storage import test_sqlite as storage_support
from tests.storage import test_compaction_context_migration as migration_support


class CompactionSuccessorMigrationTests(unittest.TestCase):
    snapshot = migration_support.CompactionContextMigrationTests.snapshot

    def setUp(self):
        fixture = storage_support.SqliteTests()
        fixture.addCleanup = self.addCleanup
        migrations = SqliteDatabase._migrations
        with patch.object(SqliteDatabase, "_migrations", lambda db: migrations(db)[:43]):
            fixture.setUp()
        self.db = fixture.db
        target = patch.object(self.db, "_migrations", return_value=migrations(self.db)[:44])
        target.start()
        self.addCleanup(target.stop)
        with self.db.transaction() as tx:
            fixture.insert_run(tx)
            tx.store_receipt("original", "original_key", {"original": True}, 201, {"retained": True},
                             "2026-12-05T02:00:00Z")
            tx.commit()

    def test_upgrade_preserves_original_rows_schema_and_rowids(self):
        before = self.snapshot()
        self.assertEqual(self.db.initialize(), 44)
        after = self.snapshot()
        self.assertEqual([row for row in after[0] if row[2] != "compaction_successors"], before[0])
        for table, rows in before[1].items():
            self.assertEqual(after[1][table][:43] if table == "schema_migrations" else after[1][table], rows)
        self.assertEqual(self.db.initialize(), 44)
        self.assertEqual(self.snapshot(), after)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_failure_rolls_back_table_triggers_and_receipt(self):
        before = self.snapshot()
        migrations = self.db._migrations()
        number, name, digest, content = migrations[-1]
        for marker in ("CREATE TRIGGER compaction_successor_origin", "CREATE TRIGGER retained_compaction_successor"):
            changed = content.replace(marker, "SELECT * FROM absent_successor_migration;\n" + marker, 1)
            with self.subTest(marker=marker), patch.object(self.db, "_migrations", return_value=[
                *migrations[:-1], (number, name, digest, changed)]), self.assertRaises(sqlite3.OperationalError):
                self.db.initialize()
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.db.initialize(), 44)

    def test_unregistered_origin_cannot_supply_successor(self):
        self.db.initialize()
        with self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
            tx.execute("INSERT INTO compaction_successors VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                "successor", "run", "ready", "original", "context", "snapshot", "input", "evaluation",
                "manifest", "assembly", "{}", "a" * 64, "2026-12-05T02:00:00Z"))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM compaction_successors").fetchone()[0], 0)
