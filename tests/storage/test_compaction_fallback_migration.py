"""Fallback decisions preserve original history and exclude successor creation."""

import json
import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase
from tests.storage import test_sqlite as storage_support
from tests.storage import test_compaction_context_migration as migration_support


class CompactionFallbackMigrationTests(unittest.TestCase):
    snapshot = migration_support.CompactionContextMigrationTests.snapshot

    def setUp(self):
        fixture = storage_support.SqliteTests()
        fixture.addCleanup = self.addCleanup
        migrations = SqliteDatabase._migrations
        with patch.object(SqliteDatabase, "_migrations", lambda db: migrations(db)[:47]):
            fixture.setUp()
        self.db = fixture.db
        target = patch.object(self.db, "_migrations", return_value=migrations(self.db)[:48])
        target.start()
        self.addCleanup(target.stop)
        with self.db.transaction() as tx:
            fixture.insert_run(tx)
            tx.store_receipt("original", "original_key", {"original": True}, 201, {"retained": True},
                             "2026-12-05T02:00:00Z")
            tx.commit()

    def test_upgrade_preserves_original_rows_schema_and_rowids(self):
        before = self.snapshot()
        self.assertEqual(self.db.initialize(), 48)
        after = self.snapshot()
        new_objects = {
            "compaction_candidate_fallbacks",
            "compaction_candidate_fallback_suppression",
            "compaction_candidate_fallback_origin",
            "compaction_candidate_fallback_artifacts",
            "compaction_candidate_fallback_no_ready",
            "compaction_candidate_fallback_no_successor",
            "compaction_candidate_fallback_no_old_fallback",
            "compaction_candidate_fallback_no_replacement",
            "compaction_fallback_receipt_has_one_decision",
            "compaction_fallback_no_candidate",
            "immutable_compaction_candidate_fallback",
            "retained_compaction_candidate_fallback",
        }
        unchanged = [row for row in after[0] if row[1] not in new_objects]
        self.assertEqual(unchanged, before[0])
        for table, rows in before[1].items():
            self.assertEqual(after[1][table][:47] if table == "schema_migrations" else after[1][table], rows)
        self.assertEqual(self.db.initialize(), 48)
        self.assertEqual(self.snapshot(), after)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_failure_rolls_back_table_index_triggers_and_receipt(self):
        before = self.snapshot()
        migrations = self.db._migrations()
        number, name, digest, content = migrations[-1]
        for marker in ("CREATE TRIGGER compaction_candidate_fallback_origin",
                       "CREATE TRIGGER retained_compaction_candidate_fallback"):
            changed = content.replace(marker, "SELECT * FROM absent_fallback_migration;\n" + marker, 1)
            with self.subTest(marker=marker), patch.object(self.db, "_migrations", return_value=[
                *migrations[:-1], (number, name, digest, changed)]), self.assertRaises(sqlite3.OperationalError):
                self.db.initialize()
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.db.initialize(), 48)

    def test_unregistered_origin_cannot_supply_fallback(self):
        self.db.initialize()
        with self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
            tx.execute("INSERT INTO compaction_candidate_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                "summary", "run_one", "original", "input", "response", "COMPACTION_CANDIDATE_INVALID",
                "evidence", "a" * 64, "{}", "{}", "b" * 64, "2026-12-05T02:00:00Z"))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM compaction_candidate_fallbacks").fetchone()[0], 0)

    def _registered_origin(self, tx, *, suffix="one", response_kind="model", evidence_kind="compaction_candidate_rejection"):
        run_id, original_id, summary_id = f"run_candidate_{suffix}", f"original_{suffix}", f"summary_{suffix}"
        workspace, session = f"workspace_candidate_{suffix}", f"session_candidate_{suffix}"
        tx.execute("INSERT INTO workspaces VALUES(?,?,?,?,?)",
                   (workspace, suffix, f"C:/candidate_{suffix}", f"volume:candidate_{suffix}", "now"))
        tx.execute("INSERT INTO sessions VALUES(?,?,?,?,?)", (session, workspace, suffix, None, "now"))
        tx.execute("INSERT INTO runs (id,session_id,workspace_id,status,graph_thread_id,created_at) "
                   "VALUES(?,?,?,'running',?,?)", (run_id, session, workspace, f"devflow:run:{run_id}", "now"))

        identity = {"run_id": run_id, "execution_epoch": 0, "graph_thread_id": f"devflow:run:{run_id}"}
        artifact_specs = (
            (f"input_{suffix}", "generic_input"), (f"manifest_{suffix}", "generic_manifest"),
            (f"assembly_{suffix}", "generic_assembly"), (f"exposure_{suffix}", "generic_tool_exposure"),
            (f"instruction_{suffix}", "context_instruction"), (f"compactor_input_{suffix}", "compactor_input"),
            (f"compactor_manifest_{suffix}", "compactor_manifest"), (f"compactor_assembly_{suffix}", "compactor_assembly"),
            (f"response_{suffix}", response_kind), (f"evidence_{suffix}", evidence_kind),
        )
        for artifact_id, kind in artifact_specs:
            tx.execute("INSERT INTO artifacts VALUES(?,?,?,?,?,?,?,NULL,NULL)",
                       (artifact_id, run_id, kind, "a" * 64, 1, "now", "restricted_raw"))
        tx.execute("INSERT INTO agent_configurations VALUES(?,?,?,?)", (run_id, "{}", "{}", "now"))
        tx.execute("INSERT INTO context_tool_exposures VALUES(?,?,?,?,?,?,?,?)", (
            f"exposure_{suffix}", run_id, "{}", "{}", "a" * 64, "b" * 64, "[]", "now"))
        for assembly_id, role, input_ref, manifest_ref, assembly_ref in (
            (original_id, "planner", f"input_{suffix}", f"manifest_{suffix}", f"assembly_{suffix}"),
            (summary_id, "compactor", f"compactor_input_{suffix}", f"compactor_manifest_{suffix}",
             f"compactor_assembly_{suffix}"),
        ):
            dispatch = json.dumps({"version": 2, "role": role, "run_id": run_id}, separators=(",", ":"))
            tx.execute("INSERT INTO generic_context_assemblies VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                assembly_id, run_id, json.dumps(identity, separators=(",", ":")), "{}", "{}", "{}",
                input_ref, manifest_ref, assembly_ref, f"exposure_{suffix}", "a" * 64, "a" * 64,
                "a" * 64, "a" * 64, dispatch, "a" * 64, "now"))
            if role == "planner":
                tx.execute("INSERT INTO agent_role_configurations VALUES(?,?,?,?,?,?,?,?,?)", (
                    run_id, role, dispatch, "a" * 64, f"instruction_{suffix}", "a" * 64,
                    "fixture", "{}", "now"))
        tx.execute("INSERT INTO agent_role_requests VALUES(?,?,?,?,?,?,?,?,?,?)", (
            original_id, run_id, "planner", json.dumps(identity, separators=(",", ":")),
            "{}", "trigger", None, 0, 0, "now"))
        tx.execute("INSERT INTO compaction_contexts VALUES(?,?,?,?,?,?,?,?)", (
            summary_id, run_id, original_id, original_id, f"instruction_{suffix}",
            json.dumps({"original": {"selection_id": "selection"}}, separators=(",", ":")), "c" * 64, "now"))
        request = json.dumps({"schema_version": 1, "type": "ModelRoleRequest", "value": {
            "request_id": summary_id, "role": "compactor", "purpose_ref": "selection"}}, separators=(",", ":"))
        tx.execute("INSERT INTO compaction_model_requests VALUES(?,?,?,?,?,?,?,?,?)", (
            summary_id, run_id, original_id, json.dumps(identity, separators=(",", ":")),
            "{}", request, "{}", "d" * 64, "now"))
        return run_id, original_id, summary_id, f"input_{suffix}", f"response_{suffix}", f"evidence_{suffix}"

    def _fallback_values(self, values):
        run_id, original_id, summary_id, input_ref, response_ref, evidence_ref = values
        return (summary_id, run_id, original_id, input_ref, response_ref,
                "COMPACTION_CANDIDATE_INVALID", evidence_ref, "a" * 64, "{}", "{}", "b" * 64, "now")

    def test_valid_rejection_row_and_artifact_kind_guard(self):
        self.db.initialize()
        with self.db.transaction() as tx:
            original = self._registered_origin(tx)
            tx.execute("INSERT INTO compaction_candidate_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       self._fallback_values(original))
            tx.commit()
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT candidate_error FROM compaction_candidate_fallbacks "
                                                  "WHERE id='summary_one'").fetchone()[0],
                             "COMPACTION_CANDIDATE_INVALID")

        with self.db.transaction() as tx:
            wrong_kind = self._registered_origin(tx, suffix="two", evidence_kind="generic_assembly")
            with self.assertRaises(sqlite3.IntegrityError):
                tx.execute("INSERT INTO compaction_candidate_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           self._fallback_values(wrong_kind))

    def test_wrong_run_and_conflicting_replacement_refuse_candidate_fallback(self):
        self.db.initialize()
        with self.db.transaction() as tx:
            values = self._registered_origin(tx)
            other_run_id = f"run_other"
            tx.execute("INSERT INTO workspaces VALUES(?,?,?,?,?)", ("workspace_other", "other", "C:/other", "volume:other", "now"))
            tx.execute("INSERT INTO sessions VALUES(?,?,?,?,?)", ("session_other", "workspace_other", "other", None, "now"))
            tx.execute("INSERT INTO runs (id,session_id,workspace_id,status,graph_thread_id,created_at) "
                       "VALUES(?,?,?,'running',?,?)", (other_run_id, "session_other", "workspace_other",
                                                          f"devflow:run:{other_run_id}", "now"))
            tx.commit()
        with self.db.transaction() as tx:
            wrong = list(self._fallback_values(values))
            wrong[1] = other_run_id
            with self.assertRaises(sqlite3.IntegrityError):
                tx.execute("INSERT INTO compaction_candidate_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", wrong)
        with self.db.transaction() as tx:
            tx.store_receipt("compaction_replacement:" + values[0], "summary_one", {}, 201, {}, "now")
            with self.assertRaises(sqlite3.IntegrityError):
                tx.execute("INSERT INTO compaction_candidate_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           self._fallback_values(values))


if __name__ == "__main__":
    unittest.main()
