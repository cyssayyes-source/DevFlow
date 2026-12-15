"""Process definition bounds and append-only migration preservation."""

from pathlib import Path
import os
import tempfile
import unittest

from contracts.validation import ContractError
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.database import _statements
from devflow.runtime.native_process_catalog import _schemas
from devflow.tools.validation import SchemaCatalog


class ProcessSchemaTests(unittest.TestCase):
    def test_direct_foreground_schema_rejects_shell_background_and_unbounded_output(self):
        from devflow.tools.validation import canonical_bytes, digest

        document, _ = _schemas()
        content = canonical_bytes(document)
        artifact = {"artifact_id": "schema", "sha256": digest(document), "size_bytes": len(content), "classification": "restricted_raw"}
        reference = {"schema_id": document["$id"], "sha256": artifact["sha256"], "document_ref": artifact}
        catalog = SchemaCatalog(lambda reference, maximum: content)
        valid = {"command": {"mode": "direct", "executable": "C:/Python/python.exe", "argv": ["-I", "-c", "pass"]},
            "cwd": ".", "timeout_seconds": 5, "max_output_bytes": 1024}
        catalog.validate(reference, valid, 1048576)
        for changes in ({"background": True}, {"timeout_seconds": 61}, {"max_output_bytes": 1048577},
                        {"command": {"mode": "shell", "interpreter": "powershell", "command_text": "echo bad"}}):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                catalog.validate(reference, {**valid, **changes}, 1048576)


class ProcessMigrationTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Real Windows patch upgrade required")
    def test_migration_preserves_populated_tool_and_patch_tables(self):
        # A real approved patch supplies all existing FK/trigger relations. The
        # upgrade is exercised below by executing only the new migration on it.
        from tests.integration.test_patch_gateway import PatchFixture
        from devflow.infrastructure.sqlite.repositories import graph_segments, run_creation, run_intents, runs
        from devflow.runtime.scheduler import RunScheduler
        import asyncio
        from unittest.mock import patch

        fixture = type("Fixture", (PatchFixture, unittest.TestCase), {})()
        self.addCleanup(fixture.doCleanups)
        original = SqliteDatabase.initialize

        def through_previous(database):
            temporary = tempfile.TemporaryDirectory()
            try:
                directory = Path(temporary.name)
                for source in database.migrations_dir.glob("*.sql"):
                    if int(source.name[:4]) < 19:
                        (directory / source.name).write_bytes(source.read_bytes())
                database.migrations_dir = directory
                return original(database)
            finally:
                database.migrations_dir = Path("backend/migrations").absolute()
                temporary.cleanup()

        # Version 18 predates retirement, clocks, native intents and protection
        # maintenance. Preserve the original workspace claim and segment gates.
        def workspace_busy(ledger, workspace_id):
            return ledger.tx.execute(
                "SELECT 1 FROM workspace_claims WHERE workspace_id=?", (workspace_id,)
            ).fetchone() is not None

        with (
            patch.object(RunScheduler, "activity_for", return_value=None),
            patch.object(runs.SqliteSchedulingLedger, "busy", workspace_busy),
            patch.object(runs, "creation_intent", return_value=None),
            patch.object(run_creation.SqliteCreationLedger, "intent", return_value=None),
            patch.object(run_intents, "for_run", return_value=None),
            patch.object(graph_segments, "UNRETIRED_GRAPH_SEGMENTS",
                         "SELECT id FROM graph_segments WHERE status IN ('reserved','unknown')"),
        ):
            with patch.object(SqliteDatabase, "initialize", through_previous):
                fixture.setup_patch()
            prepared = fixture.prepare()
            asyncio.run(fixture.approve(prepared))
            asyncio.run(fixture.gateway.execute(prepared))
        names = ("tool_calls", "tool_hook_audit", "tool_observations", "tool_call_input_invalidations",
            "change_sets", "file_changes", "patch_authorizations")
        with fixture.db.snapshot() as connection:
            before = {name: [tuple(row) for row in connection.execute("SELECT rowid,* FROM " + name)] for name in names}
        script = Path("backend/migrations/0019_process_ledger.sql").read_text(encoding="utf-8")
        with fixture.db.transaction() as tx:
            for statement in _statements(script):
                tx.execute(statement)
            tx.commit()
        with fixture.db.snapshot() as connection:
            after = {name: [tuple(row) for row in connection.execute("SELECT rowid,* FROM " + name)] for name in names}
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
