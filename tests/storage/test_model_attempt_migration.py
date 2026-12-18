"""Attempt-counter migration retains original cyclic ledgers and rejects mixing."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

from contracts.model_attempt_v1 import MAX_ATTEMPT_NUMBER, validate_attempt_request
from contracts.validation import ROOT, read_json
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.artifacts import ArtifactRef
from tests.runtime import test_agent_ledger as agent_support
from tests.runtime import test_models as model_support
from tests.runtime.loop_limits_support import insert_loop_run
from tests.runtime.test_models import encoded
from tests.runtime.test_replay_sources import ReplayChecks


@contextmanager
def old_schema():
    original = SqliteDatabase._migrations
    with patch.object(SqliteDatabase, "_migrations", lambda database: original(database)[:36]):
        yield


class MigrationEvidence:
    def snapshot(self):
        with self.db.snapshot() as reader:
            schema = [tuple(row) for row in reader.execute(
                "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name")]
            rows = {name: [tuple(row) for row in reader.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')]
                    for kind, name, _, _ in schema if kind == "table"}
            return schema, rows

    def upgrade(self):
        before = self.snapshot()
        migrations = self.db._migrations()[:37]
        with patch.object(self.db, "_migrations", return_value=migrations):
            self.assertEqual(self.db.initialize(), 37)
            after = self.snapshot()
            expected = []
            for kind, name, table, ddl in before[0]:
                if name == "model_attempts":
                    ddl = ddl.replace("attempt_no BETWEEN 1 AND 100", "attempt_no BETWEEN 1 AND 9007199254740991")
                expected.append((kind, name, table, ddl))
            self.assertEqual([row for row in after[0] if row[1] != "model_attempt_limits_mode"], expected)
            self.assertEqual(after[1]["schema_migrations"][:36], before[1]["schema_migrations"])
            for table, rows in before[1].items():
                if table != "schema_migrations":
                    self.assertEqual(after[1][table], rows, table)
            with self.db.snapshot() as reader:
                self.assertEqual(reader.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                self.assertEqual(reader.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(reader.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(len(self.db.inspect_migration_history(reader)), 37)
                self.assertEqual(reader.execute("SELECT name FROM sqlite_temp_master").fetchall(), [])
            self.assertEqual(self.db.initialize(), 37)
            self.assertEqual(self.snapshot(), after)
        return after


class AttemptMigrationTests(MigrationEvidence, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.model = model_support.ModelGatewayTests("test_completed_response_reused_after_restart_without_second_request")
        self.model.addCleanup = self.addCleanup
        with old_schema():
            self.model.setUp()
        self.db = self.model.db

    async def test_original_accepted_retry_usage_and_live_attempt_survive(self):
        f = self.model
        f.error = "MODEL_RATE_LIMITED"
        waiting = await f.gateway.request_once(f.identity, f.prepared)
        self.assertEqual(waiting.kind, "retry_wait")
        with self.db.snapshot() as reader:
            retry_at = reader.execute("SELECT retry_at FROM model_attempts WHERE id=?", (waiting.attempt_id,)).fetchone()[0]
        f.now = type(f.now).fromisoformat(retry_at) + timedelta(seconds=1)
        f.error = None
        accepted = await f.gateway.request_once(f.identity, f.prepared)
        self.assertEqual(accepted.kind, "accepted")
        f.gateway.record_usage(accepted.attempt_id, "bill", revision=2,
            usage={"input_tokens": 30, "output_tokens": 2, "cached_input_tokens": 5, "measurement_quality": "measured"})
        live = f.prepare("live")
        with self.db.transaction() as tx:
            source = dict(tx.execute("SELECT * FROM model_attempts WHERE id=?", (accepted.attempt_id,)).fetchone())
            source.update(id="retained_live", model_step_id=live.model_step_id, request_id="retained_live_request",
                          attempt_no=1, status="unknown", local_retirement_ref=None, local_finished_at=None,
                          response_ref=None, result=None, retry_ref=None, retry_at=None)
            columns = ",".join(source)
            tx.execute(f"INSERT INTO model_attempts({columns}) VALUES({','.join('?' for _ in source)})", tuple(source.values()))
            tx.execute("UPDATE model_steps SET status='requesting',current_attempt_id='retained_live' WHERE id=?", (live.model_step_id,))
            tx.commit()
        # The last row is explicit unknown storage history, not an invented retired request.
        after = self.upgrade()
        self.assertEqual(len(after[1]["model_attempts"]), 3)
        f.gateway = f.make_gateway()
        with patch.object(f, "factory", side_effect=AssertionError("No original request replay")):
            self.assertEqual(await f.gateway.request_once(f.identity, f.prepared), accepted)
        self.assertEqual(self.snapshot(), after)
        for statement in (
            "UPDATE model_attempts SET attempt_no=2 WHERE id='retained_live'",
            "DELETE FROM model_attempts WHERE id='retained_live'",
            "UPDATE model_retirements SET worker_id='changed'",
            "DELETE FROM model_usage_evidence",
        ):
            with self.subTest(statement=statement), self.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
                tx.execute(statement)

    async def test_failures_mid_rebuild_and_after_restoration_roll_back_everything(self):
        await self.model.gateway.request_once(self.model.identity, self.model.prepared)
        before = self.snapshot()
        migrations = self.db._migrations()[:37]
        number, name, checksum, script = migrations[-1]
        variants = (
            script.replace("DROP TABLE model_attempts;", "DROP TABLE model_attempts;\nSELECT * FROM migration_failure;", 1),
            script.replace("CREATE UNIQUE INDEX one_live_model_attempt_per_run",
                           "SELECT * FROM migration_failure;\nCREATE UNIQUE INDEX one_live_model_attempt_per_run", 1),
            script + "\nSELECT * FROM migration_failure;",
        )
        for index, content in enumerate(variants):
            with self.subTest(index=index):
                candidate = [*migrations[:-1], (number, name, checksum, content)]
                with patch.object(self.db, "_migrations", return_value=candidate), self.assertRaises(sqlite3.OperationalError):
                    self.db.initialize()
                self.assertEqual(self.snapshot(), before)
                with self.db.snapshot() as reader:
                    self.assertEqual(reader.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.upgrade()

    def insert_attempt(self, tx, *, run_id, step_id, ordinal, protocol="model-attempt.v1", mutate=None):
        request = deepcopy(read_json(ROOT / "fixtures/model-v2/valid.json")["ModelAttemptRequest"])
        request.update(contract_version=protocol, attempt_no=ordinal, attempt_id="boundary_attempt",
                       request_id="boundary_request")
        request["step"].update(model_step_id=step_id)
        request["step"]["context"].update(run_id=run_id, workspace_id="two")
        if mutate is not None:
            mutate(request)
        tx.execute("INSERT INTO model_attempts(id,run_id,model_step_id,attempt_no,execution_epoch,worker_id,request_id,request,"
                   "status,reserved_tokens,reserved_seconds,reserved_at) VALUES(?,?,?,?,1,'worker',?,?, 'reserved',150,5,?)",
                   ("boundary_attempt", run_id, step_id, ordinal, "boundary_request", encoded(request).decode(), self.model.now.isoformat()))
        return request

    async def test_new_protocol_counter_is_mode_bound_and_legacy_stays_capped(self):
        self.upgrade()
        f = self.model
        insert_loop_run(self.db, f.run["id"])
        with self.db.transaction() as tx:
            original = dict(tx.execute("SELECT * FROM model_steps WHERE id=?", (f.prepared.model_step_id,)).fetchone())
            artifact = dict(tx.execute("SELECT * FROM artifacts WHERE id=?", (original["input_artifact_id"],)).fetchone())
            artifact.update(id="loop_input", run_id="loop")
            tx.execute(f"INSERT INTO artifacts({','.join(artifact)}) VALUES({','.join('?' for _ in artifact)})", tuple(artifact.values()))
            step = json.loads(original["request"])
            step["context"]["run_id"] = "loop"
            step["model_step_id"] = "loop_step"
            step["input_ref"]["artifact_id"] = "loop_input"
            original.update(id="loop_step", run_id="loop", input_artifact_id="loop_input", request=encoded(step).decode(),
                            request_hash=sha256(encoded(step)).hexdigest())
            tx.execute(f"INSERT INTO model_steps({','.join(original)}) VALUES({','.join('?' for _ in original)})", tuple(original.values()))
            tx.commit()
        for ordinal in (1, 100, 101, MAX_ATTEMPT_NUMBER):
            with self.subTest(new=ordinal), self.db.transaction() as tx:
                request = self.insert_attempt(tx, run_id="loop", step_id="loop_step", ordinal=ordinal)
                validate_attempt_request(request)
        for ordinal in (1, 100):
            with self.subTest(legacy=ordinal), self.db.transaction() as tx:
                self.insert_attempt(tx, run_id=f.run["id"], step_id=f.prepared.model_step_id, ordinal=ordinal, protocol="model.v2")
        for run_id, step_id, ordinal, protocol, mutate in (
            (f.run["id"], f.prepared.model_step_id, 101, "model.v2", None),
            (f.run["id"], f.prepared.model_step_id, 1, "model-attempt.v1", None),
            ("loop", "loop_step", 1, "model.v2", None),
            ("loop", "loop_step", 0, "model-attempt.v1", None),
            ("loop", "loop_step", MAX_ATTEMPT_NUMBER + 1, "model-attempt.v1", None),
            ("loop", "loop_step", 101, "model-attempt.v1", lambda value: value.update(attempt_no=101.0)),
            ("loop", "loop_step", 1, "model-attempt.v1", lambda value: value.update(attempt_no=True)),
            ("loop", "loop_step", 101, "model-attempt.v1", lambda value: value.update(attempt_id="foreign")),
            ("loop", "loop_step", 101, "model-attempt.v1", lambda value: value.update(request_id="foreign")),
            ("loop", "loop_step", 101, "model-attempt.v1", lambda value: value.update(execution_epoch=2)),
            ("loop", "loop_step", 101, "model-attempt.v1", lambda value: value["step"].update(model_step_id="foreign")),
            ("loop", "loop_step", 101, "model-attempt.v1", lambda value: value["step"]["context"].update(run_id="foreign")),
        ):
            with self.subTest(run_id=run_id, ordinal=ordinal, protocol=protocol, mutate=mutate), self.db.transaction() as tx:
                with self.assertRaises(sqlite3.IntegrityError):
                    self.insert_attempt(tx, run_id=run_id, step_id=step_id, ordinal=ordinal, protocol=protocol, mutate=mutate)


class AgentHistoryMigrationTests(MigrationEvidence, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = agent_support.AgentLedgerTests("test_semantic_plan_acceptance_restart_and_candidate_never_terminalize")
        self.f.addCleanup = self.addCleanup
        with old_schema():
            self.f.setUp()
        self.db = self.f.db

    async def test_actual_plan_acceptance_completion_and_original_artifacts_survive(self):
        f = self.f
        _, proposal = await f.plan()
        acceptance = await f.acceptance()
        receipt = await f.ledger.accept_step(f.identity, acceptance)
        f.current = replace(f.current, step_id=None)
        report = await f.adopt("reporter", {"kind": "final_report", "report": "Original report", "evidence_ids": []})
        candidate = await f.ledger.stage_completion(f.identity, report)
        before = self.upgrade()
        f.ledger = f.restart()
        self.assertEqual(await f.ledger.stage_completion(f.identity, report), candidate)
        self.assertEqual((await f.ledger.plan_snapshot(f.identity)).plan.pointer, proposal.pointer)
        self.assertTrue(receipt)
        self.assertEqual(self.snapshot(), before)
        with self.db.snapshot() as reader:
            for row in reader.execute("SELECT id,content_hash,size,classification FROM artifacts"):
                content = f.model.store.read_internal(ArtifactRef(row[0], row[1], row[2], row[3]), run_id=f.identity.run_id)
                self.assertEqual(sha256(content).hexdigest(), row[1])


@unittest.skipUnless(os.name == "nt", "Original Windows read and model replay history")
class ReplayHistoryMigrationTests(MigrationEvidence, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixture = type("AttemptReplayFixture", (ReplayChecks, unittest.IsolatedAsyncioTestCase), {})
        self.original = fixture("test_full_group_has_exact_original_sources_and_restarts")
        self.original.addCleanup = self.addCleanup
        self.original.addAsyncCleanup = self.addAsyncCleanup
        self.original.enterAsyncContext = self.enterAsyncContext
        with old_schema():
            self.original.setUp()
        self.db = self.original.f.db

    async def asyncSetUp(self):
        await self.original.asyncSetUp()

    async def test_original_unexecuted_mapping_and_closed_group_survive(self):
        original = self.original
        f = await original.completed(execute=False)
        f.configurations.revoke(f.binding.config_id, expected_version=f.binding.config_version)
        await original.cycle.close_tool_group(f.identity, original.group)
        await original.cycle.verify_tool_group(f.identity, original.group)
        after = self.upgrade()
        self.assertEqual(len(after[1]["role_tool_mappings"]), 1)
        self.assertEqual(len(after[1]["tool_group_closures"]), 1)
        self.assertEqual(len(after[1]["model_replay_sources"]), 0)
        calls = len(f.http_calls)
        self.assertEqual(await f.role_service().load_tool_group(f.identity, original.decision.group_ref), original.group)
        self.assertEqual(len(f.http_calls), calls)
        self.assertEqual(self.snapshot(), after)

    async def test_original_executed_mapping_and_acquired_replay_survive(self):
        original = self.original
        f = await original.completed()
        replay = f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        material = replay.unit(unit_id="original-read", ordinal=1)
        self.assertIn("needle second", material.messages[1]["message"]["content"])
        result = original.gateway.result(f.identity, original.group.call_ids[0])
        self.assertIsNotNone(result)
        after = self.upgrade()
        self.assertEqual(len(after[1]["role_tool_mappings"]), 1)
        self.assertEqual(len(after[1]["model_replay_sources"]), 1)
        calls = len(f.http_calls)
        self.assertEqual(f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now), replay)
        self.assertEqual(original.gateway.result(f.identity, original.group.call_ids[0]), result)
        self.assertEqual(len(f.http_calls), calls)
        self.assertEqual(self.snapshot(), after)


if __name__ == "__main__":
    unittest.main()
