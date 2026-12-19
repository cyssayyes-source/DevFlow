"""Adoption adds immutable original links without changing version44 history."""

from dataclasses import asdict
import json
import sqlite3
import unittest
from unittest.mock import patch

from tests.support.sqlite import historical_runtime
from devflow.infrastructure.sqlite import SqliteDatabase
from tests.runtime.support import NOW, RuntimeFixture
from tests.storage import test_sqlite as storage_support
from tests.storage import test_compaction_context_migration as migration_support


class CompactionAdoptionMigrationTests(unittest.TestCase):
    snapshot = migration_support.CompactionContextMigrationTests.snapshot

    def setUp(self):
        fixture = storage_support.SqliteTests()
        fixture.addCleanup = self.addCleanup
        migrations = SqliteDatabase._migrations
        with patch.object(SqliteDatabase, "_migrations", lambda db: migrations(db)[:44]):
            fixture.setUp()
        self.db = fixture.db
        target = patch.object(self.db, "_migrations", return_value=migrations(self.db)[:45])
        target.start()
        self.addCleanup(target.stop)
        with self.db.transaction() as tx:
            fixture.insert_run(tx)
            tx.store_receipt("original", "original_key", {"original": True}, 201, {"retained": True},
                             "2026-12-05T02:00:00Z")
            tx.commit()

    def test_upgrade_retains_original_rows_schema_and_rowids(self):
        before = self.snapshot()
        self.assertEqual(self.db.initialize(), 45)
        after = self.snapshot()
        self.assertEqual([row for row in after[0] if row[2] != "compaction_adoptions"], before[0])
        for table, rows in before[1].items():
            self.assertEqual(after[1][table][:44] if table == "schema_migrations" else after[1][table], rows)
        self.assertEqual(self.db.initialize(), 45)
        self.assertEqual(self.snapshot(), after)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_failure_rolls_back_new_table_and_triggers(self):
        before = self.snapshot()
        migrations = self.db._migrations()
        number, name, digest, content = migrations[-1]
        for marker in ("CREATE TRIGGER compaction_adoption_origin", "CREATE TRIGGER retained_compaction_adoption"):
            changed = content.replace(marker, "SELECT * FROM absent_adoption_migration;\n" + marker, 1)
            with self.subTest(marker=marker), patch.object(self.db, "_migrations", return_value=[
                *migrations[:-1], (number, name, digest, changed)]), self.assertRaises(sqlite3.OperationalError):
                self.db.initialize()
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.db.initialize(), 45)

    def test_missing_registered_successor_cannot_be_adopted(self):
        self.db.initialize()
        with self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
            tx.execute("INSERT INTO compaction_adoptions VALUES(?,?,?,?,?,?,?,?)", (
                "successor", "run", "step", "segment", "a" * 64, "{}", "b" * 64, "2026-12-05T02:00:00Z"))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM compaction_adoptions").fetchone()[0], 0)


class SyntheticAdoptionStorageTests(RuntimeFixture, unittest.TestCase):
    """Synthetic ledger metadata proves SQL constraints, not graph authorization.

    Run creation and scheduling are real. Downstream rows and artifact metadata
    are deliberately SQL fixtures, with every production FK and trigger enabled.
    No graph, Provider, artifact-byte verification, or adoption service is used.
    """

    snapshot = migration_support.CompactionContextMigrationTests.snapshot
    fixture_hash = "a" * 64

    def setUp(self):
        migrations = SqliteDatabase._migrations
        with historical_runtime(44):
            self.setup_runtime()
            self.run_id = self.new_run()["id"]
            self.identity = self.scheduler.schedule(self.run_id)
        target = patch.object(self.db, "_migrations", return_value=migrations(self.db)[:45])
        target.start()
        self.addCleanup(target.stop)
        self.identity_json = json.dumps(asdict(self.identity), sort_keys=True)
        self._seed_origin()

    @staticmethod
    def _insert(tx, table, **row):
        columns = ",".join(row)
        parameters = ",".join("?" for _ in row)
        tx.execute(f"INSERT INTO {table} ({columns}) VALUES ({parameters})", tuple(row.values()))

    def _artifact(self, tx, artifact_id, kind):
        self._insert(tx, "artifacts", id=artifact_id, run_id=self.run_id, kind=kind,
                     content_hash=self.fixture_hash, size=0, created_at=NOW,
                     classification="restricted_raw")

    def _assembly(self, tx, assembly_id, role):
        for suffix in ("input", "manifest", "assembly"):
            self._artifact(tx, assembly_id + "_" + suffix, "generic_context_" + suffix)
        self._insert(tx, "generic_context_assemblies", assembly_id=assembly_id, run_id=self.run_id,
                     identity=self.identity_json, context="{}", source_guard="{}",
                     manifest=json.dumps({"role": role}), input_ref=assembly_id + "_input",
                     manifest_ref=assembly_id + "_manifest", assembly_ref=assembly_id + "_assembly",
                     exposure_ref="exposure", input_hash=self.fixture_hash,
                     manifest_hash=self.fixture_hash, assembly_hash=self.fixture_hash,
                     exposure_hash=self.fixture_hash, dispatch_spec=json.dumps({"version": 2, "role": role}),
                     dispatch_hash=self.fixture_hash, created_at=NOW)

    def _step(self, tx, **overrides):
        row = dict(id="successor", run_id=self.run_id, request_id="successor", role="planner",
                   expected_output_schema="synthetic", request="{}", request_hash=self.fixture_hash,
                   basis="{}", input_artifact_id="replacement", input_hash=self.fixture_hash,
                   input_bound=0, counter_version="synthetic", status="prepared", created_at=NOW)
        row.update(overrides)
        self._insert(tx, "model_steps", **row)

    def _attempt(self, tx, **overrides):
        row = dict(id="successor_attempt", run_id=self.run_id, model_step_id="successor", attempt_no=1,
                   execution_epoch=self.identity.execution_epoch, worker_id="worker",
                   request_id="successor_attempt_request", request="{}", status="failed",
                   reserved_tokens=0, reserved_seconds=0.0, reserved_at=NOW)
        row.update(overrides)
        self._insert(tx, "model_attempts", **row)

    def _segment(self, tx, **overrides):
        row = dict(id="segment", run_id=self.run_id, execution_epoch=self.identity.execution_epoch,
                   worker_id="worker", operation="advance", request_hash=self.fixture_hash,
                   request="{}", status="settled", position="{}", drain="{}",
                   reserved_at=NOW, finished_at=NOW)
        row.update(overrides)
        self._insert(tx, "graph_segments", **row)

    def _adopt(self, tx, **overrides):
        row = dict(successor_id="successor", run_id=self.run_id, model_step_id="successor",
                   graph_segment_id="segment", link_hash="b" * 64, binding='{"synthetic":true}',
                   binding_hash="c" * 64, created_at=NOW)
        row.update(overrides)
        self._insert(tx, "compaction_adoptions", **row)

    def _seed_origin(self):
        with self.db.transaction() as tx:
            self._insert(tx, "agent_configurations", run_id=self.run_id,
                         requirements="{}", loop_policy="{}", created_at=NOW)
            self._artifact(tx, "instruction", "context_instruction")
            self._insert(tx, "agent_role_configurations", run_id=self.run_id, role="planner",
                         dispatch_spec=json.dumps({"run_id": self.run_id, "role": "planner"}),
                         dispatch_hash=self.fixture_hash, instruction_ref="instruction",
                         instruction_hash=self.fixture_hash, instruction_version="synthetic",
                         expected_output_schema="synthetic", created_at=NOW)
            run = tx.execute("SELECT * FROM runs WHERE id=?", (self.run_id,)).fetchone()
            self._insert(tx, "agent_role_requests", id="original", run_id=self.run_id, role="planner",
                         identity=self.identity_json, origin="{}", purpose_ref="purpose",
                         based_input_seq=run["applied_input_seq"],
                         context_revision=run["context_revision"], created_at=NOW)
            self._artifact(tx, "exposure", "generic_tool_exposure")
            self._insert(tx, "context_tool_exposures", exposure_id="exposure", run_id=self.run_id,
                         profile="{}", exposure="{}", exposure_hash=self.fixture_hash,
                         config_hash=self.fixture_hash, catalog_refs="[]", created_at=NOW)
            self._assembly(tx, "original", "planner")
            self._assembly(tx, "summary", "compactor")
            self._artifact(tx, "snapshot", "agent_context_snapshot")
            self._insert(tx, "agent_context_snapshots", source_ref="snapshot", run_id=self.run_id,
                         request_id="original", identity=self.identity_json, role="planner",
                         document="{}", content_hash=self.fixture_hash, created_at=NOW)
            self._insert(tx, "agent_context_bindings", assembly_id="original", source_ref="snapshot",
                         run_id=self.run_id, basis="{}", created_at=NOW)
            self._insert(tx, "compaction_contexts", assembly_id="summary", run_id=self.run_id,
                         task_request_id="original", task_context_id="original", instruction_ref="instruction",
                         binding='{"original":{"selection_id":"selection"}}',
                         binding_hash=self.fixture_hash, created_at=NOW)
            request = {"schema_version": 1, "type": "ModelRoleRequest", "value": {
                "request_id": "summary", "role": "compactor", "purpose_ref": "selection"}}
            self._insert(tx, "compaction_model_requests", id="summary", run_id=self.run_id,
                         task_request_id="original", identity=self.identity_json, origin="{}",
                         request=json.dumps(request), binding="{}", binding_hash=self.fixture_hash,
                         created_at=NOW)
            self._artifact(tx, "summary_response", "model_response")
            self._step(tx, id="summary_step", request_id="summary", role="compactor",
                       input_artifact_id="summary_input")
            self._attempt(tx, id="summary_attempt", model_step_id="summary_step",
                          request_id="summary_attempt_request", status="completed", response_ref="summary_response")
            self._insert(tx, "model_retirements", id="summary_retirement", attempt_id="summary_attempt",
                         execution_epoch=self.identity.execution_epoch, worker_id="worker",
                         request_task_done=1, provider_closed=1, recorded_at=NOW)
            tx.execute("UPDATE model_attempts SET local_finished_at=?,local_retirement_ref=? WHERE id=?",
                       (NOW, "summary_retirement", "summary_attempt"))
            tx.execute("UPDATE model_steps SET status='completed',accepted_attempt_id=?,response_ref=? WHERE id=?",
                       ("summary_attempt", "summary_response", "summary_step"))
            for reference, kind in (("candidate", "compaction_candidate"), ("history", "compaction_history"),
                                    ("evidence", "compaction_ready_evidence"),
                                    ("replacement", "compaction_replacement_input"),
                                    ("evaluation", "compaction_replacement_evaluation"),
                                    ("manifest", "compaction_successor_manifest"),
                                    ("assembly", "compaction_successor_assembly")):
                self._artifact(tx, reference, kind)
            self._insert(tx, "compaction_ready", id="summary", run_id=self.run_id,
                         model_step_id="summary_step", attempt_id="summary_attempt",
                         retirement_ref="summary_retirement", candidate_ref="candidate", history_ref="history",
                         evidence_ref="evidence", binding="{}", binding_hash=self.fixture_hash, created_at=NOW)
            self._insert(tx, "compaction_successors", id="successor", run_id=self.run_id, ready_id="summary",
                         original_request_id="original", original_context_id="original",
                         original_snapshot_ref="snapshot", input_ref="replacement", evaluation_ref="evaluation",
                         manifest_ref="manifest", assembly_ref="assembly", binding="{}",
                         binding_hash=self.fixture_hash, created_at=NOW)
            self._segment(tx)
            tx.commit()

    def test_populated_upgrade_accepts_prepared_original_and_reinitializes(self):
        with self.db.transaction() as tx:
            self._step(tx)
            tx.commit()
        before = self.snapshot()
        self.assertEqual(self.db.initialize(), 45)
        after = self.snapshot()
        self.assertEqual([row for row in after[0] if row[2] != "compaction_adoptions"], before[0])
        for table, rows in before[1].items():
            self.assertEqual(after[1][table][:44] if table == "schema_migrations" else after[1][table], rows)
        with self.db.transaction() as tx:
            self._adopt(tx)
            tx.commit()
        adopted = self.snapshot()
        self.assertEqual(len(adopted[1]["compaction_adoptions"]), 1)
        self.assertEqual(self.db.initialize(), 45)
        self.assertEqual(self.snapshot(), adopted)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_wrong_prepared_step_binding_is_rejected_without_changes(self):
        self.db.initialize()
        before = self.snapshot()
        for changes in ({"id": "different_step"}, {"request_id": "different_request"},
                        {"role": "actor"}, {"input_artifact_id": "original_input"},
                        {"status": "failed"}, {"status": "requesting"}):
            with self.subTest(changes=changes), self.assertRaisesRegex(sqlite3.IntegrityError, "original prepared"), \
                    self.db.transaction() as tx:
                self._step(tx, **changes)
                self._adopt(tx, model_step_id=changes.get("id", "successor"))
            self.assertEqual(self.snapshot(), before)

    def test_any_original_attempt_prevents_adoption_even_after_retirement(self):
        self.db.initialize()
        with self.db.transaction() as tx:
            self._step(tx)
            tx.commit()
        before = self.snapshot()
        for status in ("reserved", "requesting", "completed", "failed", "cancelled", "unknown"):
            for retired in (False, True):
                with self.subTest(status=status, retired=retired), \
                        self.assertRaisesRegex(sqlite3.IntegrityError, "original prepared"), \
                        self.db.transaction() as tx:
                    self._attempt(tx, status=status)
                    if retired:
                        self._insert(tx, "model_retirements", id="retirement", attempt_id="successor_attempt",
                                     execution_epoch=self.identity.execution_epoch, worker_id="worker",
                                     request_task_done=1, provider_closed=1, recorded_at=NOW)
                        tx.execute("UPDATE model_attempts SET local_finished_at=?,local_retirement_ref=? WHERE id=?",
                                   (NOW, "retirement", "successor_attempt"))
                    self._adopt(tx)
                self.assertEqual(self.snapshot(), before)

    def test_only_original_run_and_settled_advance_owner_are_accepted(self):
        foreign_run = self.new_run("third")["id"]
        self.db.initialize()
        with self.db.transaction() as tx:
            self._step(tx)
            tx.commit()
        before = self.snapshot()
        variants = ({"run_id": foreign_run}, {"worker_id": "other_worker"},
                    {"execution_epoch": self.identity.execution_epoch + 1}, {"operation": "start"},
                    {"operation": "resume"}, {"operation": "apply_inputs"},
                    {"status": "unknown", "position": None, "drain": None},
                    {"status": "reserved", "position": None, "drain": None, "finished_at": None})
        for changes in variants:
            with self.subTest(changes=changes), self.assertRaisesRegex(sqlite3.IntegrityError, "original prepared"), \
                    self.db.transaction() as tx:
                self._segment(tx, id="other_segment", **changes)
                self._adopt(tx, graph_segment_id="other_segment")
            self.assertEqual(self.snapshot(), before)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "original prepared"), self.db.transaction() as tx:
            self._adopt(tx, run_id=foreign_run)
        self.assertEqual(self.snapshot(), before)

    def test_adoption_is_atomic_unique_immutable_and_retained(self):
        self.db.initialize()
        with self.db.transaction() as tx:
            self._step(tx)
            tx.commit()
        before = self.snapshot()
        with self.assertRaises(sqlite3.OperationalError), self.db.transaction() as tx:
            self._adopt(tx)
            tx.execute("SELECT * FROM absent_after_adoption")
        self.assertEqual(self.snapshot(), before)
        with self.db.transaction() as tx:
            self._adopt(tx)
            tx.commit()
        adopted = self.snapshot()
        with self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
            self._adopt(tx)
        self.assertEqual(self.snapshot(), adopted)
        for sql, message in (("UPDATE compaction_adoptions SET binding='{}'", "immutable"),
                             ("DELETE FROM compaction_adoptions", "retained")):
            with self.subTest(sql=sql), self.assertRaisesRegex(sqlite3.IntegrityError, message), \
                    self.db.transaction() as tx:
                tx.execute(sql)
            self.assertEqual(self.snapshot(), adopted)


if __name__ == "__main__":
    unittest.main()
