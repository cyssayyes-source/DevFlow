"""Version49 retains history and binds failure decisions to retired summaries."""

from dataclasses import asdict
import json
import sqlite3
import unittest
from unittest.mock import patch

from tests.support.sqlite import historical_runtime
from devflow.infrastructure.sqlite import SqliteDatabase
from tests.runtime.support import NOW, RuntimeFixture
from tests.storage import test_compaction_adoption_migration as adoption_support
from tests.storage import test_compaction_context_migration as migration_support
from tests.storage import test_compaction_fallback_migration as fallback_support


class FailedCompactionFallbackMigrationTests(RuntimeFixture, unittest.TestCase):
    """Real creation and SQL constraints; downstream model metadata is synthetic.

    These fixtures do not exercise graph proof, artifact bytes or the failure
    inspector. All production foreign keys and triggers remain enabled.
    """

    snapshot = migration_support.CompactionContextMigrationTests.snapshot
    _insert = staticmethod(adoption_support.SyntheticAdoptionStorageTests._insert)
    _artifact = adoption_support.SyntheticAdoptionStorageTests._artifact
    _assembly = adoption_support.SyntheticAdoptionStorageTests._assembly
    _step = adoption_support.SyntheticAdoptionStorageTests._step
    _attempt = adoption_support.SyntheticAdoptionStorageTests._attempt
    fixture_hash = "a" * 64

    def setUp(self):
        migrations = SqliteDatabase._migrations
        with historical_runtime(48):
            self.setup_runtime()
            self.run_id = self.new_run()["id"]
            self.identity = self.scheduler.schedule(self.run_id)
        target = patch.object(self.db, "_migrations", return_value=migrations(self.db)[:49])
        target.start()
        self.addCleanup(target.stop)
        self.identity_json = json.dumps(asdict(self.identity), sort_keys=True)

    def _origin(self, tx, *, step=None, attempt=None, result=None, retirement=None,
                response=True, evidence_kind="compaction_failure_evidence", retire=True):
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
                     based_input_seq=run["applied_input_seq"], context_revision=run["context_revision"],
                     created_at=NOW)
        self._artifact(tx, "exposure", "generic_tool_exposure")
        self._insert(tx, "context_tool_exposures", exposure_id="exposure", run_id=self.run_id,
                     profile="{}", exposure="{}", exposure_hash=self.fixture_hash,
                     config_hash=self.fixture_hash, catalog_refs="[]", created_at=NOW)
        self._assembly(tx, "original", "planner")
        self._assembly(tx, "summary", "compactor")
        self._insert(tx, "compaction_contexts", assembly_id="summary", run_id=self.run_id,
                     task_request_id="original", task_context_id="original", instruction_ref="instruction",
                     binding='{"original":{"selection_id":"selection"}}',
                     binding_hash=self.fixture_hash, created_at=NOW)
        request = {"schema_version": 1, "type": "ModelRoleRequest", "value": {
            "request_id": "summary", "role": "compactor", "purpose_ref": "selection"}}
        self._insert(tx, "compaction_model_requests", id="summary", run_id=self.run_id,
                     task_request_id="original", identity=self.identity_json, origin="{}",
                     request=json.dumps(request), binding="{}", binding_hash=self.fixture_hash, created_at=NOW)
        self._artifact(tx, "summary_response", "model_response")
        self._artifact(tx, "failure_evidence", evidence_kind)
        self._step(tx, **(dict(id="summary_step", request_id="summary", role="compactor",
                              input_artifact_id="summary_input", status="failed") | (step or {})))
        result_document = {"status": "failed", "error_code": "MODEL_RESPONSE_INVALID",
                           "response_complete": False, "finish_reason": "error", "continuation_ref": None}
        result_document.update(result or {})
        self._attempt(tx, **(dict(id="summary_attempt", model_step_id="summary_step",
            request_id="summary_attempt_request", status="failed",
            response_ref="summary_response" if response else None,
            result=json.dumps(result_document), error_code="MODEL_RESPONSE_INVALID", started_at=NOW,
            local_finished_at=NOW, local_retirement_ref="summary_retirement" if retire else None) | (attempt or {})))
        if retire:
            self._insert(tx, "model_retirements", **(dict(id="summary_retirement", attempt_id="summary_attempt",
                execution_epoch=self.identity.execution_epoch, worker_id="worker",
                request_task_done=1, provider_closed=1, recorded_at=NOW) | (retirement or {})))

    def _failure(self, tx, **overrides):
        row = dict(id="summary", run_id=self.run_id, original_request_id="original",
            original_input_ref="original_input", attempt_id="summary_attempt", retirement_ref="summary_retirement",
            response_ref="summary_response", error_code="MODEL_RESPONSE_INVALID", evidence_ref="failure_evidence",
            suppression_key="c" * 64, suppression="{}", binding="{}", binding_hash="d" * 64, created_at=NOW)
        self._insert(tx, "compaction_failure_fallbacks", **(row | overrides))

    def _candidate(self, tx):
        self._artifact(tx, "rejection", "compaction_candidate_rejection")
        self._insert(tx, "compaction_candidate_fallbacks", id="summary", run_id=self.run_id,
            original_request_id="original", original_input_ref="original_input", response_ref="summary_response",
            candidate_error="COMPACTION_CANDIDATE_INVALID", evidence_ref="rejection",
            suppression_key="c" * 64, suppression="{}", binding="{}", binding_hash="d" * 64, created_at=NOW)

    def test_populated_upgrade_preserves_every_existing_row_and_schema_except_receipt_guard(self):
        with self.db.transaction() as tx:
            self._origin(tx)
            values = fallback_support.CompactionFallbackMigrationTests._registered_origin(self, tx, suffix="retained")
            tx.execute("INSERT INTO compaction_candidate_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       fallback_support.CompactionFallbackMigrationTests._fallback_values(self, values))
            tx.store_receipt("compaction_fallback:" + values[0], values[2], {"retained": True},
                             201, {"original": "candidate"}, NOW)
            tx.commit()
        before = self.snapshot()
        self.assertEqual(self.db.initialize(), 49)
        after = self.snapshot()
        added_names = {row[1] for row in after[0]} - {row[1] for row in before[0]}
        replaced = "compaction_fallback_receipt_has_one_decision"
        self.assertEqual([row for row in after[0] if row[1] not in added_names and row[1] != replaced],
                         [row for row in before[0] if row[1] != replaced])
        self.assertNotEqual(next(row for row in after[0] if row[1] == replaced),
                            next(row for row in before[0] if row[1] == replaced))
        for table, rows in before[1].items():
            self.assertEqual(after[1][table][:48] if table == "schema_migrations" else after[1][table], rows, table)
        self.assertEqual(self.db.initialize(), 49)
        self.assertEqual(self.snapshot(), after)
        with self.db.transaction() as tx:
            self._failure(tx)
            tx.store_receipt("compaction_fallback:" + self.run_id, "summary", {}, 201, {"original": "failure"}, NOW)
            tx.commit()
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_migration_failure_restores_old_receipt_guard_tables_indexes_and_rows(self):
        with self.db.transaction() as tx:
            self._origin(tx)
            self._candidate(tx)
            tx.store_receipt("compaction_fallback:" + self.run_id, "summary", {}, 201, {"original": True}, NOW)
            tx.commit()
        before = self.snapshot()
        migrations = self.db._migrations()
        number, name, digest, content = migrations[-1]
        for marker in ("CREATE TRIGGER compaction_failure_fallback_origin",
                       "CREATE TRIGGER compaction_fallback_receipt_has_one_decision",
                       "CREATE TRIGGER retained_compaction_failure_fallback"):
            changed = content.replace(marker, "SELECT * FROM absent_failure_fallback_migration;\n" + marker, 1)
            with self.subTest(marker=marker), patch.object(self.db, "_migrations", return_value=[
                *migrations[:-1], (number, name, digest, changed)]), self.assertRaises(sqlite3.OperationalError):
                self.db.initialize()
            self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.db.initialize(), 49)

    def test_response_may_be_absent_and_decision_is_immutable_and_retained(self):
        self.db.initialize()
        with self.db.transaction() as tx:
            self._origin(tx, response=False)
            self._failure(tx, response_ref=None)
            tx.store_receipt("compaction_fallback:" + self.run_id, "summary", {}, 201, {}, NOW)
            tx.commit()
        before = self.snapshot()
        for sql in ("UPDATE compaction_failure_fallbacks SET error_code=error_code",
                    "DELETE FROM compaction_failure_fallbacks"):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
                tx.execute(sql)
            self.assertEqual(self.snapshot(), before)

    def test_uncertain_or_nonfinal_summary_cannot_register_failure(self):
        self.db.initialize()
        cases = (
            {"step": {"role": "planner"}},
            {"step": {"status": "prepared"}},
            {"attempt": {"status": "unknown"}},
            {"attempt": {"started_at": None}},
            {"attempt": {"retry_ref": "retry_original"}},
            {"attempt": {"retry_at": NOW}},
            {"retire": False},
            {"retirement": {"worker_id": "other_worker"}},
            {"attempt": {"execution_epoch": self.identity.execution_epoch + 1},
             "retirement": {"execution_epoch": self.identity.execution_epoch + 1}},
            {"result": {"status": "unknown"}},
            {"result": {"error_code": "MODEL_REQUEST_FAILED"}},
            {"result": {"response_complete": True}},
            {"result": {"response_complete": 0}},
            {"result": {"continuation_ref": "old_continuation"}},
            {"result": {"finish_reason": "stop"}},
        )
        for case in cases:
            with self.subTest(case=case), self.db.transaction() as tx:
                self._origin(tx, **case)
                with self.assertRaisesRegex(sqlite3.IntegrityError, "retired original failure"):
                    self._failure(tx)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM compaction_failure_fallbacks").fetchone()[0], 0)

    def test_later_or_unretired_attempt_and_wrong_original_ref_are_rejected(self):
        self.db.initialize()
        for branch in ("later", "unretired", "wrong_response", "wrong_input", "wrong_evidence"):
            with self.subTest(branch=branch), self.db.transaction() as tx:
                self._origin(tx)
                overrides = {}
                if branch in {"later", "unretired"}:
                    step = "summary_step"
                    if branch == "unretired":
                        self._step(tx, id="other", request_id="other", input_artifact_id="original_input")
                        step = "other"
                    self._attempt(tx, id="other_attempt", model_step_id=step, attempt_no=2,
                                  request_id="other_attempt_request", status="failed", started_at=NOW)
                elif branch == "wrong_response":
                    overrides["response_ref"] = "original_input"
                elif branch == "wrong_input":
                    overrides["original_input_ref"] = "summary_input"
                else:
                    overrides["evidence_ref"] = "summary_response"
                with self.assertRaises(sqlite3.IntegrityError):
                    self._failure(tx, **overrides)

    def test_existing_replacement_or_candidate_excludes_failure_decision(self):
        self.db.initialize()
        for prior in ("replacement", "candidate"):
            with self.subTest(prior=prior), self.db.transaction() as tx:
                self._origin(tx)
                if prior == "replacement":
                    tx.store_receipt("compaction_replacement:" + self.run_id, "summary", {}, 201, {}, NOW)
                else:
                    self._candidate(tx)
                    tx.store_receipt("compaction_fallback:" + self.run_id, "summary", {}, 201, {}, NOW)
                with self.assertRaises(sqlite3.IntegrityError):
                    self._failure(tx)

    def test_failure_excludes_other_decision_families_and_replacement_receipt(self):
        self.db.initialize()
        with self.db.transaction() as tx:
            self._origin(tx)
            self._failure(tx)
            tx.commit()
        statements = (
            ("INSERT INTO compaction_ready VALUES(?,?,?,?,?,?,?,?,?,?,?)",
             ("summary", self.run_id, "summary_step", "summary_attempt", "summary_retirement",
              "summary_response", "summary_response", "failure_evidence", "{}", "a" * 64, NOW)),
            ("INSERT INTO compaction_successors VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
             ("successor", self.run_id, "summary", "original", "original", "original_input", "original_input",
              "failure_evidence", "original_manifest", "original_assembly", "{}", "a" * 64, NOW)),
            ("INSERT INTO compaction_fallbacks VALUES(?,?,?,?,?,?,?,?,?,?,?)",
             ("summary", self.run_id, "summary", "original", "original_input", "failure_evidence",
              "c" * 64, "{}", "{}", "d" * 64, NOW)),
        )
        for sql, parameters in statements:
            with self.subTest(table=sql), self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
                tx.execute(sql, parameters)
        with self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
            self._candidate(tx)
        with self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
            tx.store_receipt("compaction_replacement:" + self.run_id, "summary", {}, 201, {}, NOW)

    def test_receipt_cannot_precede_decision_and_fault_rolls_back_decision_with_receipt(self):
        self.db.initialize()
        with self.db.transaction() as tx:
            self._origin(tx)
            tx.commit()
        before = self.snapshot()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "exactly one original decision"), self.db.transaction() as tx:
            tx.store_receipt("compaction_fallback:" + self.run_id, "summary", {}, 201, {}, NOW)
        self.assertEqual(self.snapshot(), before)
        with self.assertRaises(sqlite3.OperationalError), self.db.transaction() as tx:
            self._failure(tx)
            tx.store_receipt("compaction_fallback:" + self.run_id, "summary", {}, 201, {}, NOW)
            tx.execute("SELECT * FROM absent_after_fallback_receipt")
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
