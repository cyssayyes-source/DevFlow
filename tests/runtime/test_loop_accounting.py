"""Read real ledgers; new attempt mutations below are explicit storage fixtures."""

from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import unittest
from unittest.mock import patch

from contracts.run_accounting_v1 import decode_accounting, encode_accounting
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.accounting import read_loop_accounting
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.budgets import read_budget
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.tools.validation import canonical_bytes
from tests.runtime.loop_limits_support import insert_loop_run
from tests.runtime.support import RuntimeFixture
from tests.runtime import test_logical_preparation as logical


NOW = "2040-01-01T00:00:00Z"


class LoopAccountingTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.old = self.new_run()
        self.run_id = insert_loop_run(self.db, self.old["id"])
        self.scheduler.clock = lambda: datetime(2040, 1, 1, tzinfo=timezone.utc)

    def projection(self):
        with self.db.snapshot() as reader:
            before = tuple(reader.iterdump())
            result = read_loop_accounting(reader, self.run_id)
            self.assertEqual(tuple(reader.iterdump()), before)
        self.assertEqual(decode_accounting(encode_accounting(result)), result)
        return result

    def step(self):
        publication = self.store.publish_raw(self.run_id, b"storage fixture")
        with self.db.transaction() as tx:
            SqliteArtifactRegistry(self.db).register(tx, publication, kind="model", created_at=NOW)
            tx.execute("INSERT INTO budget_accounts(run_id) VALUES (?)", (self.run_id,))
            tx.execute("INSERT INTO model_steps(id,run_id,request_id,role,expected_output_schema,request,request_hash,"
                "basis,input_artifact_id,input_hash,input_bound,counter_version,status,created_at) "
                "VALUES('step',?,'step_request','planner','fixture','{}',?,'{}',?,?,10,'fixture','prepared',?)",
                (self.run_id, sha256(b"{}").hexdigest(), publication.reference.artifact_id,
                 publication.reference.sha256, NOW))
            tx.commit()

    def reserve(self, tx, ordinal):
        identifier = "attempt_" + str(ordinal)
        request = {"contract_version": "model-attempt.v1", "attempt_id": identifier, "attempt_no": ordinal,
                   "execution_epoch": 1, "request_id": identifier,
                   "step": {"contract_version": "model.v2", "model_step_id": "step", "context": {"run_id": self.run_id}}}
        tx.execute("INSERT INTO model_attempts(id,run_id,model_step_id,attempt_no,execution_epoch,worker_id,"
                   "request_id,request,status,reserved_tokens,reserved_seconds,reserved_at) "
                   "VALUES(?,?,'step',?,1,'worker',?,?,'reserved',100,5,?)",
                   (identifier, self.run_id, ordinal, identifier, canonical_bytes(request).decode(), NOW))
        tx.execute("UPDATE budget_accounts SET version=version+1,model_attempts=model_attempts+1,"
                   "reserved_tokens=reserved_tokens+100,reserved_seconds=reserved_seconds+5 WHERE run_id=?", (self.run_id,))
        return identifier

    def retire(self, tx, identifier, *, charge=100, quality="unknown"):
        reference = "retirement_" + identifier
        tx.execute("INSERT INTO model_retirements VALUES(?,?,1,'worker',1,1,?)", (reference, identifier, NOW))
        tx.execute("UPDATE model_attempts SET status='failed',local_finished_at=?,local_retirement_ref=?,"
                   "charged_tokens=?,measurement_quality=? WHERE id=?", (NOW, reference, charge, quality, identifier))
        tx.execute("UPDATE budget_accounts SET version=version+1,consumed_tokens=consumed_tokens+?,"
                   "reserved_tokens=reserved_tokens-100,reserved_seconds=reserved_seconds-5 WHERE run_id=?", (charge, self.run_id))

    def test_queued_has_truthful_zero_accounting_and_old_budget_is_unchanged(self):
        result = self.projection()
        self.assertEqual(result["limits"], {"mode": "loop_only.v1", "max_loops": 3})
        self.assertEqual(result["consumed"], {"logical_steps": 0, "model_attempts": 0, "tokens": 0,
                                            "graph_steps": 0, "active_seconds": 0})
        self.assertEqual(result["measurement_quality"], "measured")
        self.assertNotIn("deadline_at", result)
        with self.db.snapshot() as reader:
            old = read_budget(reader, self.old["id"])
            with self.assertRaisesRegex(AdmissionDenied, "LOOP_ACCOUNTING_REQUIRED"):
                read_loop_accounting(reader, self.old["id"])
            self.assertEqual(read_budget(reader, self.old["id"]), old)
            self.assertEqual(result["limits_ref"], reader.execute(
                "SELECT config_hash FROM run_configurations WHERE run_id=?", (self.run_id,)).fetchone()[0])
            with self.assertRaisesRegex(AdmissionDenied, "RUN_CONFIGURATION_UNAVAILABLE"):
                read_loop_accounting(reader, "missing")

    def test_original_retry_rows_not_ordinals_and_late_usage_delta_do_not_recount_steps(self):
        self.step()
        with self.db.transaction() as tx:
            first = self.reserve(tx, 1)
            self.retire(tx, first)
            second = self.reserve(tx, 101)
            tx.commit()
        pending = self.projection()
        self.assertEqual((pending["consumed"]["logical_steps"], pending["consumed"]["model_attempts"]), (1, 2))
        self.assertEqual((pending["consumed"]["tokens"], pending["reserved"]["tokens"]), (100, 100))
        self.assertEqual(pending["reserved"]["active_seconds"], 5)
        with self.db.transaction() as tx:
            self.retire(tx, second, charge=20, quality="measured")
            tx.execute("UPDATE model_steps SET status='superseded' WHERE id='step'")
            tx.commit()
        settled = self.projection()
        self.assertEqual(settled["consumed"]["tokens"], 120)
        self.assertEqual(settled["measurement_quality"], "unknown")
        with self.db.transaction() as tx:
            tx.execute("UPDATE model_attempts SET charged_tokens=30,measurement_quality='estimated' WHERE id=?", (first,))
            tx.execute("UPDATE budget_accounts SET version=version+1,consumed_tokens=consumed_tokens-70 WHERE run_id=?", (self.run_id,))
            tx.commit()
        corrected = self.projection()
        self.assertEqual((corrected["consumed"]["tokens"], corrected["measurement_quality"]), (50, "estimated"))
        self.assertEqual((corrected["consumed"]["logical_steps"], corrected["consumed"]["model_attempts"]), (1, 2))
        self.assertEqual(corrected["reserved"], {"tokens": 0, "active_seconds": 0})
        with self.db.transaction() as tx:
            self.reserve(tx, 102)
            self.assertEqual(read_loop_accounting(tx, self.run_id)["consumed"]["model_attempts"], 3)
        self.assertEqual(self.projection(), corrected)

    def test_reader_uses_persisted_active_interval_without_clock_or_implicit_checkpoint(self):
        identity = self.scheduler.schedule(self.run_id)
        clock = [0]
        timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: clock[0])
        timer.configure(identity)
        with self.db.transaction() as tx:
            timer.begin(tx, identity)
            tx.commit()
        clock[0] = 120_125_000_000
        self.assertEqual(self.projection()["consumed"]["active_seconds"], 0)
        with self.db.transaction() as tx:
            timer.checkpoint(tx, identity)
            self.assertEqual(read_loop_accounting(tx, self.run_id)["consumed"]["active_seconds"], 120.125)
        self.assertEqual(self.projection()["consumed"]["active_seconds"], 0)
        with self.db.transaction() as tx:
            timer.close(tx, identity, reason="human", evidence={"kind": "test", "identity": asdict(identity)})
            tx.commit()
        with patch.object(timer, "_clock", side_effect=AssertionError("Read must not sample clock")):
            self.assertEqual(self.projection()["consumed"]["active_seconds"], 120.125)
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER active_time_reject_legacy_seconds")
            tx.execute("UPDATE budget_accounts SET active_seconds=active_seconds+1 WHERE run_id=?", (self.run_id,))
            with self.assertRaisesRegex(StorageError, "RUN_ACCOUNTING_CORRUPT"):
                read_loop_accounting(tx, self.run_id)
        self.assertEqual(self.projection()["consumed"]["active_seconds"], 120.125)

    def test_snapshot_remains_at_original_transaction_during_a_committed_update(self):
        self.step()
        original = self.projection()
        with self.db.snapshot() as reader:
            self.assertEqual(read_loop_accounting(reader, self.run_id), original)
            with self.db.transaction() as tx:
                self.reserve(tx, 101)
                tx.commit()
            self.assertEqual(read_loop_accounting(reader, self.run_id), original)
        self.assertEqual(self.projection()["consumed"]["model_attempts"], 1)

    def test_missing_or_inconsistent_persisted_ledger_is_not_reported_as_zero(self):
        self.step()
        original = self.projection()
        for statement in ("DELETE FROM budget_accounts WHERE run_id='loop'",
                          "UPDATE budget_accounts SET model_attempts=1 WHERE run_id='loop'",
                          "UPDATE budget_accounts SET consumed_tokens=1 WHERE run_id='loop'",
                          "UPDATE budget_accounts SET reserved_tokens=1 WHERE run_id='loop'",
                          "UPDATE budget_accounts SET reserved_seconds=1 WHERE run_id='loop'",
                          "UPDATE budget_accounts SET active_seconds=1e999 WHERE run_id='loop'"):
            with self.subTest(statement=statement), self.db.transaction() as tx:
                tx.execute(statement)
                with self.assertRaisesRegex(StorageError, "RUN_ACCOUNTING_CORRUPT"):
                    read_loop_accounting(tx, self.run_id)
        self.assertEqual(self.projection(), original)
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_run_configuration")
            tx.execute("UPDATE run_configurations SET config_hash=? WHERE run_id=?", ("0" * 64, self.run_id))
            with self.assertRaisesRegex(StorageError, "RUN_LIMITS_CORRUPT"):
                read_loop_accounting(tx, self.run_id)


class LogicalAccountingPreparationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = logical.LogicalPreparationTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.f.setUp()

    async def test_original_preparation_receipts_count_once_even_when_superseded_or_at_limit(self):
        f = self.f
        request = f.role_request("original_role")
        first = await f.prepare(request)
        with f.db.snapshot() as reader:
            before = read_loop_accounting(reader, f.identity.run_id)
        self.assertEqual(before["consumed"]["logical_steps"], 1)
        self.assertEqual(before["consumed"]["model_attempts"], 0)
        self.assertEqual(await f.prepare(request), first)
        with f.db.transaction() as tx:
            tx.execute("UPDATE model_steps SET status='superseded' WHERE id=?", (first.step.model_step_id,))
            tx.commit()
        await f.prepare(f.role_request("second_role"))
        limit = await f.prepare(f.role_request("third_role"))
        self.assertEqual(limit.consumed_loops, 2)
        with f.db.snapshot() as reader:
            result = read_loop_accounting(reader, f.identity.run_id)
            self.assertEqual(result["consumed"]["logical_steps"], 2)
            self.assertEqual(result["consumed"]["model_attempts"], 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM command_receipts WHERE scope=?",
                ("logical_step:" + f.identity.run_id,)).fetchone()[0], 3)
        self.assertEqual((f.requests, f.transports, f.credential_reads), ([], [], []))
