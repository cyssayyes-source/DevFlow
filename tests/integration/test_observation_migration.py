"""0034 -> 0035 retains actual read, patch, process and validation evidence."""

import asyncio
from contextlib import contextmanager
import os
import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.tools.native_types import NativeObservation
from devflow.tools.readonly import ReadOnlyTools
from tests.integration.test_patch_gateway import PatchFixture
from tests.integration.test_process_validation import ValidationProcessFixture
from tests.integration.test_readonly_gateway import GatewayFixture
from tests.support.sqlite import historical_runtime


@contextmanager
def original_schema():
    migrations = SqliteDatabase._migrations
    with historical_runtime(34), patch.object(SqliteDatabase, "_migrations", lambda database: migrations(database)[:34]):
        yield


class MigrationEvidence:
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def snapshot(self):
        with self.db.snapshot() as connection:
            schema = [tuple(row) for row in connection.execute(
                "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name")]
            tables = [row[1] for row in schema if row[0] == "table" and row[1] != "schema_migrations"]
            rows = {table: [tuple(row) for row in connection.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid')]
                for table in tables}
            history = [tuple(row) for row in connection.execute("SELECT * FROM schema_migrations ORDER BY version")]
            return schema, rows, history

    def assert_upgrade(self, *, interrupted=False):
        # Keep A2's original migration window independent of later A1 migrations.
        migrations = self.db._migrations()[:35]
        with patch.object(self.db, "_migrations", return_value=migrations):
            self._assert_upgrade(interrupted=interrupted)

    def _assert_upgrade(self, *, interrupted=False):
        before_schema, before_rows, before_history = self.snapshot()
        self.assertEqual(len(before_history), 34)
        if interrupted:
            migrations = self.db._migrations()
            number, name, checksum, script = migrations[-1]
            faulty = [*migrations[:-1], (number, name, checksum, script + "\nSELECT * FROM interrupted_upgrade;")]
            with patch.object(self.db, "_migrations", return_value=faulty), self.assertRaises(sqlite3.OperationalError):
                self.db.initialize()
            self.assertEqual(self.snapshot(), (before_schema, before_rows, before_history))
        self.assertEqual(self.db.initialize(), 35)
        schema, rows, history = self.snapshot()
        expected = []
        for kind, name, table, ddl in before_schema:
            if kind == "table" and name == "tool_calls":
                ddl = ddl.replace("'apply_patch','execute_process'))", "'apply_patch','execute_process','observe'))")
            expected.append((kind, name, table, ddl))
        self.assertEqual(schema, expected)
        self.assertEqual(rows, before_rows)
        self.assertEqual(history[:34], before_history)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(len(self.db.inspect_migration_history(connection)), 35)
        for statement in ("DELETE FROM tool_calls", "UPDATE tool_calls SET request='{}'"):
            with self.subTest(statement=statement), self.assertRaises(sqlite3.IntegrityError):
                with self.db.transaction() as tx:
                    tx.execute(statement)
        self.assertEqual(self.db.initialize(), 35)
        self.assertEqual(self.snapshot(), (schema, rows, history))


@unittest.skipUnless(os.name == "nt", "Original Windows Gateway evidence")
class ObservationReadMigrationTests(MigrationEvidence, GatewayFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with original_schema():
            self.setup_gateway()

    async def test_original_success_unknown_claim_and_results_survive_atomic_upgrade(self):
        prepared = self.prepare()
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        uncertain = self.prepare("unknown")
        with patch.object(ReadOnlyTools, "read_file", return_value=NativeObservation({}, {})):
            unknown = await self.gateway.execute(uncertain)
        self.assertEqual(unknown.status, "unknown")
        self.assert_upgrade(interrupted=True)
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("No original call replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)
            self.assertEqual(await self.gateway.execute(uncertain), unknown)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_observations").fetchone()[0], 1)


@unittest.skipUnless(os.name == "nt", "Original Windows patch journal")
class ObservationPatchMigrationTests(MigrationEvidence, PatchFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with original_schema():
            self.setup_patch()

    async def test_original_consumed_approval_file_images_and_results_survive(self):
        prepared = self.prepare()
        await self.approve(prepared)
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        self.assert_upgrade()
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("No old write replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM patch_authorizations").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM file_changes WHERE status='applied'").fetchone()[0], 2)
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"updated one.txt\n")


@unittest.skipUnless(os.name == "nt", "Original Windows process and validation journal")
class ObservationValidationMigrationTests(MigrationEvidence, ValidationProcessFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with original_schema():
            self.setup_validation_process()

    async def test_original_process_disposal_validation_capture_and_supersession_survive(self):
        prepared = self.prepare_validation()
        await self.approve(prepared)
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        first, observed = self.validation_result()
        self.assertTrue(observed["report_verified"])
        self.assertTrue(observed["disposed"])
        same_scope = self.prepare_validation(self.validation_request(supersedes_id=first["id"]), call_id="same_scope")
        self.gateway.plan(same_scope)
        self.assert_upgrade(interrupted=True)
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("No old process replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT supersedes_id FROM validation_requests WHERE call_id='same_scope'").fetchone()[0], first["id"])
            self.assertEqual(connection.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT disposed FROM process_results").fetchone()[0], 1)
        self.assert_document_closure(first)


if __name__ == "__main__":
    unittest.main()
