"""Add independent preparation contexts without modifying version40 history."""

import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase
from tests.storage import test_sqlite as storage_support


class CompactionContextMigrationTests(unittest.TestCase):
    def setUp(self):
        fixture = storage_support.SqliteTests()
        fixture.addCleanup = self.addCleanup
        original = SqliteDatabase._migrations
        with patch.object(SqliteDatabase, "_migrations", lambda db: original(db)[:40]):
            fixture.setUp()
        self.db = fixture.db
        target = patch.object(self.db, "_migrations", return_value=original(self.db)[:41])
        target.start()
        self.addCleanup(target.stop)
        with self.db.transaction() as tx:
            fixture.insert_run(tx)
            tx.store_receipt("original", "original_key", {"original": True}, 201, {"retained": True},
                             "2026-12-05T02:00:00Z")
            tx.commit()

    def snapshot(self):
        with self.db.snapshot() as connection:
            schema = [tuple(row) for row in connection.execute(
                "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type,name")]
            rows = {row[1]: [tuple(item) for item in connection.execute(f'SELECT rowid,* FROM "{row[1]}" ORDER BY rowid')]
                    for row in schema if row[0] == "table"}
            return schema, rows

    def test_upgrade_preserves_every_existing_schema_and_row_and_replays(self):
        before = self.snapshot()
        self.assertEqual(self.db.initialize(), 41)
        after = self.snapshot()
        self.assertEqual([row for row in after[0] if row[2] != "compaction_contexts"], before[0])
        for table, rows in before[1].items():
            self.assertEqual(after[1][table][:40] if table == "schema_migrations" else after[1][table], rows)
        self.assertEqual(self.db.initialize(), 41)
        self.assertEqual(self.snapshot(), after)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_create_failure_rolls_back_new_table_triggers_and_version(self):
        before = self.snapshot()
        migrations = self.db._migrations()[:41]
        number, name, digest, content = migrations[-1]
        for marker in ("CREATE TRIGGER compaction_context_binding", "CREATE TRIGGER retained_compaction_context"):
            changed = content.replace(marker, "SELECT * FROM absent_compaction_migration;\n" + marker, 1)
            with self.subTest(marker=marker), patch.object(self.db, "_migrations", return_value=[
                *migrations[:-1], (number, name, digest, changed)]), self.assertRaises(sqlite3.OperationalError):
                self.db.initialize()
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.db.initialize(), 41)
