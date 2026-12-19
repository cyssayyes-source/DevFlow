"""Populated tool-ledger upgrade keeps exact identities, facts and constraints."""

import asyncio
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories import graph_segments, run_creation, run_intents
from devflow.runtime.inputs import InputService
from devflow.runtime.scheduler import RunScheduler
from devflow.tools.readonly import ReadOnlyTools
from tests.integration.test_readonly_gateway import GatewayFixture, NOW
from tests.support.sqlite import historical_runtime


class PatchMigrationTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.migrations = Path(temporary.name)
        source = Path(__file__).resolve().parents[2] / "backend" / "migrations"
        for migration in sorted(source.glob("*.sql")):
            if int(migration.name[:4]) <= 14:
                shutil.copy2(migration, self.migrations / migration.name)
        original = SqliteDatabase.initialize

        def old_version(database):
            return original(SqliteDatabase(database.path, migrations_dir=self.migrations))

        # Version 14 has no active-time clock, creation intent or segment retirement.
        self.enterContext(patch.object(RunScheduler, "activity_for", return_value=None))
        self.enterContext(patch.object(run_intents, "for_run", return_value=None))
        self.enterContext(patch.object(graph_segments, "UNRETIRED_GRAPH_SEGMENTS",
                                       "SELECT id FROM graph_segments WHERE status IN ('reserved','unknown')"))
        with (
            historical_runtime(14),
            patch.object(run_creation.SqliteCreationLedger, "intent", return_value=None),
            patch.object(SqliteDatabase, "initialize", old_version),
        ):
            self.setup_gateway(portable=True)

    async def test_populated_upgrade_preserves_rows_order_fks_and_immutable_facts(self):
        await self.gateway.execute(self.prepare("success"))
        self.gateway._plan(self.gateway._document(self.prepare("planned")))
        with patch.object(ReadOnlyTools, "read_file", side_effect=RuntimeError("lost result")):
            await self.gateway.execute(self.prepare("unknown"))
        InputService(self.scheduler, self.store).guidance(self.run["id"],
            {"kind": "guidance", "text": "Invalidate the remaining old plan"}, idempotency_key="guidance")
        with self.db.transaction() as tx:
            tx.execute("INSERT INTO tool_hook_audit(call_id,hook_id,phase,outcome,occurred_at) VALUES (?,?,?, ?,?)",
                       ("success", "trusted_audit", "after", "completed", NOW))
            tx.commit()
        tables = ("tool_calls", "tool_observations", "tool_hook_audit", "tool_call_input_invalidations")
        with self.db.snapshot() as connection:
            before = {table: [dict(row) for row in connection.execute(f"SELECT rowid,* FROM {table} ORDER BY rowid")]
                      for table in tables}
            checksums = list(connection.execute("SELECT * FROM schema_migrations ORDER BY version"))
            triggers = {row[0]: row[1] for row in connection.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'")}
        with patch.object(self.db, "_migrations", return_value=self.db._migrations()[:15]):
            self.assertEqual(self.db.initialize(), 15)
        with self.db.snapshot() as connection:
            for table in tables:
                self.assertEqual(before[table], [dict(row) for row in connection.execute(f"SELECT rowid,* FROM {table} ORDER BY rowid")])
            self.assertEqual(checksums, list(connection.execute("SELECT * FROM schema_migrations WHERE version<=14 ORDER BY version")))
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("SELECT name FROM sqlite_master WHERE name LIKE 'patch_upgrade_%'").fetchall(), [])
            after_triggers = {row[0]: row[1] for row in connection.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'")}
            for name, statement in triggers.items():
                self.assertEqual("".join(statement.split()), "".join(after_triggers[name].split()), name)
        for sql in ("UPDATE tool_calls SET status='planned' WHERE id='success'",
                    "UPDATE tool_observations SET adopted=0 WHERE call_id='success'",
                    "DELETE FROM tool_hook_audit WHERE call_id='success'",
                    "UPDATE tool_calls SET reservation_id='forbidden' WHERE id='planned'"):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError):
                with self.db.transaction() as tx:
                    tx.execute(sql)
                    tx.commit()

    async def test_failed_upgrade_rolls_back_all_rebuilt_tables(self):
        await self.gateway.execute(self.prepare("success"))
        migration = Path(__file__).resolve().parents[2] / "backend" / "migrations" / "0015_patch_journal.sql"
        target = self.migrations / migration.name
        target.write_bytes(migration.read_bytes() + b"\nSELECT * FROM deliberately_missing_upgrade_table;\n")
        with self.assertRaises(sqlite3.OperationalError):
            SqliteDatabase(self.db.path, migrations_dir=self.migrations).initialize()
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 14)
            self.assertEqual(connection.execute("SELECT status FROM tool_calls WHERE id='success'").fetchone()[0], "succeeded")
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_observations").fetchone()[0], 1)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertIsNone(connection.execute("SELECT 1 FROM sqlite_master WHERE name='change_sets'").fetchone())
