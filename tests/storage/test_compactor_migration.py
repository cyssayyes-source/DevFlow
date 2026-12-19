"""Preparation role storage changes preserve the complete original model ledger."""

import asyncio
import sqlite3
import unittest
from unittest.mock import patch

from contracts.validation import loads
from tests.support.sqlite import historical_runtime
from devflow.application.common.errors import AdmissionDenied
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_agent_ledger as ledger_support
from tests.runtime import test_agent_runtime as runtime_support
from tests.runtime import test_attempt_role_candidates as attempt_support
from tests.runtime import test_models as model_support
from tests.storage import test_model_attempt_migration as migration_support


setUpModule = attempt_support.setUpModule


class MigrationEvidence:
    snapshot = migration_support.MigrationEvidence.snapshot

    def upgrade(self):
        before = self.snapshot()
        migrations = self.db._migrations()[:40]
        with patch.object(self.db, "_migrations", return_value=migrations):
            self.assertEqual(self.db.initialize(), 40)
            after = self.snapshot()
            expected = []
            for kind, name, table, ddl in before[0]:
                if name in {"model_steps", "agent_role_configurations"}:
                    original = "CHECK(role IN ('planner','actor','evaluator','reporter'))"
                    self.assertEqual(ddl.count(original), 1)
                    ddl = ddl.replace(original, "CHECK(role IN ('planner','actor','evaluator','reporter','compactor'))")
                expected.append((kind, name, table, ddl))
            self.assertEqual(after[0], expected)
            self.assertEqual(after[1]["schema_migrations"][:39], before[1]["schema_migrations"])
            for table, rows in before[1].items():
                if table != "schema_migrations":
                    self.assertEqual(after[1][table], rows, table)
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(len(self.db.inspect_migration_history(connection)), 40)
                self.assertEqual(connection.execute("SELECT name FROM sqlite_temp_master").fetchall(), [])
            self.assertEqual(self.db.initialize(), 40)
            self.assertEqual(self.snapshot(), after)
        return after


class OriginalModelMigrationTests(MigrationEvidence, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.model = model_support.ModelGatewayTests()
        self.model.addCleanup = self.addCleanup
        self.enterContext(historical_runtime(39))
        self.model.setUp()
        self.db = self.model.db

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_actual_retry_adoption_usage_and_unknown_history_survive(self):
        await migration_support.AttemptMigrationTests.test_original_accepted_retry_usage_and_live_attempt_survive(self)

    async def test_failure_at_each_rebuild_phase_rolls_back_original_history(self):
        f = self.model
        self.assertEqual((await f.gateway.request_once(f.identity, f.prepared)).kind, "accepted")
        before = self.snapshot()
        migrations = self.db._migrations()[:40]
        number, name, checksum, script = migrations[-1]
        points = ("DROP TABLE model_attempts;", "DROP TABLE model_steps;",
                  "CREATE UNIQUE INDEX one_live_model_attempt_per_run", "DROP TABLE compactor_upgrade_model_steps;")
        for point in points:
            self.assertEqual(script.count(point), 1)
            content = script.replace(point, "SELECT * FROM compactor_migration_failure;\n" + point, 1)
            with self.subTest(point=point), patch.object(self.db, "_migrations", return_value=[
                    *migrations[:-1], (number, name, checksum, content)]):
                with self.assertRaises(sqlite3.OperationalError):
                    self.db.initialize()
            self.assertEqual(self.snapshot(), before)
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 39)
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.upgrade()

    async def test_compactor_storage_is_not_an_existing_gateway_permission(self):
        self.upgrade()
        f = self.model
        with self.db.snapshot() as connection:
            row = dict(connection.execute("SELECT * FROM model_steps WHERE id=?", (f.prepared.model_step_id,)).fetchone())
        row.update(id="compactor_storage", request_id="compactor_storage", role="compactor")
        statement = f"INSERT INTO model_steps({','.join(row)}) VALUES({','.join('?' for _ in row)})"
        # Storage compatibility only: this deliberately unexecuted SQL fixture
        # is rolled back and does not claim a valid compactor request or profile.
        with self.db.transaction() as tx:
            tx.execute(statement, tuple(row.values()))
            with self.assertRaises(sqlite3.IntegrityError):
                tx.execute("UPDATE model_steps SET role='planner' WHERE id='compactor_storage'")
        for role in ("invented", "Compactor", ""):
            with self.subTest(role=role), self.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
                tx.execute(statement, tuple((row | {"role": role}).values()))
        before = self.snapshot()
        with self.assertRaises(ValueError):
            f.gateway.register_step(f.identity, "compactor_storage", loads(row["request"]), role="compactor",
                expected_output_schema="unpublished-summary", basis=f.basis,
                input_token_bound=row["input_bound"], counter_version=row["counter_version"])
        self.assertEqual(self.snapshot(), before)


class OriginalAgentLedgerMigrationTests(MigrationEvidence, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = ledger_support.AgentLedgerTests()
        self.f.addCleanup = self.addCleanup
        self.enterContext(historical_runtime(39))
        self.f.setUp()
        self.db = self.f.db

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_actual_plan_acceptance_and_completion_remain_original(self):
        await migration_support.AgentHistoryMigrationTests.test_actual_plan_acceptance_completion_and_original_artifacts_survive(self)


class OriginalRoleContextMigrationTests(MigrationEvidence, runtime_support.AgentRuntimeFixture,
                                         unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(historical_runtime(39))
        self.setup_agent()
        # Schema 39 predates the per-Run Skill catalog introduced by migration 56.
        self.enterContext(patch.object(self.sources, "prepare_run_skill_catalog", return_value=None))

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_original_role_context_and_prepared_checkpoint_survive(self):
        request, step = await self.prepare_first_request()
        position = await self.driver.inspect()
        before = self.upgrade()
        self.assertEqual(await self.runtime.prepare_model_step(self.identity, request), step)
        self.assertEqual(await self.driver.inspect(), position)
        self.assertEqual(self.snapshot(), before)
        with self.db.transaction() as tx:
            row = dict(tx.execute("SELECT * FROM agent_role_configurations WHERE run_id=? AND role='planner'",
                                  (self.identity.run_id,)).fetchone())
            spec = loads(row["dispatch_spec"])
            spec["role"] = "compactor"
            row.update(role="compactor", dispatch_spec=canonical_bytes(spec).decode())
            tx.execute(f"INSERT INTO agent_role_configurations({','.join(row)}) VALUES({','.join('?' for _ in row)})",
                       tuple(row.values()))
            with self.assertRaises(sqlite3.IntegrityError):
                tx.execute("DELETE FROM agent_role_configurations WHERE role='compactor'")
        with self.assertRaisesRegex(AdmissionDenied, "AGENT_ROLE_UNAVAILABLE"):
            await self.runtime.prepare_role_request(self.identity, "compactor", request.purpose_ref, None)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((self.requests, self.credential_reads), ([], []))


class OriginalAttemptRoleMigrationTests(MigrationEvidence, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = attempt_support.AttemptRoleCandidateTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.enterContext(historical_runtime(39))
        self.f.setUp()
        self.db = self.f.s.db

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.f.asyncSetUp()

    async def test_original_large_attempt_candidate_and_replay_survive(self):
        f, s = self.f, self.f.s
        outcome = await f.adopt(large=True)
        decision = await f.service().load_role_decision(s.identity, outcome)
        replay = s.sources.replay.acquire(s.identity, f.f.step.model_step_id, server_now=s.now)
        before = self.upgrade()
        with patch.object(s.store, "publish_raw", side_effect=AssertionError("new publication")):
            self.assertEqual(await f.service().load_role_decision(s.identity, outcome), decision)
            self.assertEqual(s.sources.replay.acquire(s.identity, f.f.step.model_step_id, server_now=s.now), replay)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(f.http_calls), 1)
        self.assertEqual(f.f.accounting()["consumed"]["logical_steps"], 1)

    async def test_original_tool_group_mapping_preserves_protocol_and_identity(self):
        f, s = self.f, self.f.s
        f.kind = "tools"
        outcome = await f.adopt()
        service = f.service()
        decision = await service.load_role_decision(s.identity, outcome)
        group = await service.load_tool_group(s.identity, decision.group_ref)
        with self.db.transaction() as tx:
            original = service.original_group(tx, s.identity, group)
        before = self.upgrade()
        with self.db.transaction() as tx:
            self.assertEqual(f.service().original_group(tx, s.identity, group), original)
        self.assertEqual(await f.service().load_tool_group(s.identity, decision.group_ref), group)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(f.http_calls), 1)
        for statement in ("UPDATE role_tool_mappings SET ordinal=ordinal+1", "DELETE FROM role_tool_groups"):
            with self.subTest(statement=statement), self.db.transaction() as tx, self.assertRaises(sqlite3.IntegrityError):
                tx.execute(statement)


if __name__ == "__main__":
    unittest.main()
