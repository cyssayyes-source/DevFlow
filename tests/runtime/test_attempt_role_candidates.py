"""New role adoption over the actual A76 source/Gateway, with offline HTTP.

Role origin and the prepared checkpoint callback are the explicit A76 fixtures.
No production RunGraph, tool execution or public generation is claimed here.
"""

from contextlib import nullcontext
from dataclasses import replace
from hashlib import sha256
import sqlite3
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import ContractError, loads
from devflow.agent.decisions import StepCandidate, ToolDecision
from devflow.agent.role_output_attempt import PreparedAttemptRoleOutput
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.model_dispatch import GenericModelDispatch
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.application.common.errors import StorageError
from devflow.runtime.role_candidates import RoleCandidateContext, RoleCandidateService
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_attempt_gateway as support
from tests.runtime import test_role_candidates as legacy


setUpModule = support.setUpModule


class AttemptRoleCandidateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f = support.AttemptGatewayTests()
        self.f.addCleanup, self.f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        source = support.support.source_support.GenericSourceTests
        expose = source.expose
        original_migrations = SqliteDatabase._migrations
        old = self._testMethodName == "test_migration_is_atomic_and_preserves_original_history"
        schema = patch.object(SqliteDatabase, "_migrations", lambda db: original_migrations(db)[:38]) if old else nullcontext()
        with schema, patch.object(source, "expose", lambda owner, tools=None, role="actor": expose(owner, role=role)):
            self.f.setUp()
        self.s = self.f.s
        self.kind = "text"
        self.http_calls = []
        base = self.f.f.make_dispatch()

        async def handler(request):
            self.http_calls.append(request)
            if self.kind == "tools":
                output = [{"type": "function_call", "call_id": "original_call", "name": "read_workspace",
                           "arguments": canonical_bytes({"path": "README.md", "start_line": 1, "max_lines": 20}).decode()}]
            else:
                text = canonical_bytes({"kind": "step_candidate", "rationale": "Ready for validation", "evidence_ids": []}).decode()
                output = [{"type": "message", "role": "assistant", "status": "completed",
                           "content": [{"type": "output_text", "text": text}]}]
            return httpx.Response(200, json={"status": "completed", "output": output,
                                            "usage": {"input_tokens": 13, "output_tokens": 7}})

        async def checkpoint(identity, step):
            self.assertEqual((identity, step), (self.s.identity, self.f.step))

        dispatch = GenericModelDispatch(self.s.sources, artifacts_factory=base.artifacts_factory,
            credentials_factory=base.credentials_factory, http_transport_factory=lambda spec: httpx.MockTransport(handler))
        self.f.gateway = ModelGateway(self.s.db, self.s.scheduler, self.s.store, dispatch.factory,
            protocol=ModelProtocol.ATTEMPT_V1, provider_check=dispatch.check,
            source_check=self.s.sources.source_check, tool_check=self.s.sources.tool_check,
            checkpoint_check=checkpoint, clock=lambda: self.s.now, jitter=lambda: 0)

    async def asyncSetUp(self):
        await self.f.asyncSetUp()

    def service(self):
        def context(tx, identity, source):
            self.assertEqual(identity, self.s.identity)
            return RoleCandidateContext(source.basis, frozenset())
        return RoleCandidateService(self.s.scheduler, self.s.store, context=context,
                                    source_check=self.s.sources.source_check)

    async def adopt(self, *, large=False):
        if large:
            self.f.seed_retired_history()
        outcome = await self.f.gateway.request_once(self.s.identity, self.f.step)
        self.assertEqual(outcome.kind, "accepted", outcome)
        return outcome

    def register(self, service, prepared):
        with self.s.db.transaction() as tx:
            decision = service.register(tx, self.s.identity, prepared)
            tx.commit()
        return decision

    async def test_attempt_101_text_registration_and_rebuild_preserve_full_original(self):
        outcome = await self.adopt(large=True)
        service = self.service()
        prepared = service.prepare(self.s.identity, outcome)
        self.assertIs(type(prepared.output), PreparedAttemptRoleOutput)
        with self.s.db.snapshot() as db:
            request = loads(db.execute("SELECT request FROM model_attempts WHERE id=?", (outcome.attempt_id,)).fetchone()[0])
        self.assertEqual(request["attempt_no"], 101)
        self.assertEqual(prepared.output.request_sha256, sha256(canonical_bytes(request)).hexdigest())
        decision = self.register(service, prepared)
        self.assertIsInstance(decision, StepCandidate)
        with self.s.db.transaction() as tx:
            service.decision_check(tx, self.s.identity, decision)
        before = self.f.facts()
        with patch("devflow.runtime.role_candidates.prepare_attempt_role_output", side_effect=AssertionError("parse")), \
                patch.object(self.s.store, "publish_raw", side_effect=AssertionError("publish")), \
                patch.object(self.s.store, "read_internal", side_effect=AssertionError("read")):
            self.assertEqual(await self.service().load_role_decision(self.s.identity, outcome), decision)
        self.assertEqual(self.f.facts(), before)
        self.assertEqual(len(self.http_calls), 1)
        self.assertEqual(self.f.accounting()["consumed"]["logical_steps"], 1)

    async def test_native_mapping_preserves_v2_artifact_and_original_authority(self):
        self.kind = "tools"
        outcome = await self.adopt()
        service = self.service()
        prepared = service.prepare(self.s.identity, outcome)
        decision = self.register(service, prepared)
        self.assertIsInstance(decision, ToolDecision)
        group = await service.load_tool_group(self.s.identity, decision.group_ref)
        with self.s.db.transaction() as tx:
            mappings = service.group_check(tx, self.s.identity, group)
        self.assertEqual(len(mappings), 1)
        original = mappings[0]
        self.assertEqual(original.provider_call_id, "original_call")
        self.assertEqual(original.invocation["tool"], self.s.tool)
        self.assertEqual(original.scope["contract_version"], "model.v2")
        with self.s.db.transaction() as tx:
            self.s.sources.invalidate(tx, run_id=self.s.identity.run_id, source_id=self.s.trigger_id,
                expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.s.now)
            tx.commit()
        before = self.f.facts()
        reopened = self.service()
        self.assertEqual(await reopened.load_role_decision(self.s.identity, outcome), decision)
        with self.s.db.transaction() as tx:
            self.assertEqual(reopened.original_group(tx, self.s.identity, group), mappings)
        with self.s.db.transaction() as tx, self.assertRaises(AdmissionDenied):
            reopened.group_check(tx, self.s.identity, group)
        self.assertEqual(self.f.facts(), before)
        with self.s.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)

    async def test_publication_proof_and_current_source_recheck_poison_registration(self):
        outcome = await self.adopt()
        service = self.service()
        prepared = service.prepare(self.s.identity, outcome)
        for changed in (replace(prepared, adoption_hash="0" * 64),
                        replace(prepared, output=replace(prepared.output, request_sha256="0" * 64))):
            with self.s.db.transaction() as tx:
                with self.assertRaises(ArtifactIntegrityError):
                    service.register(tx, self.s.identity, changed)
                with self.assertRaises(StorageError):
                    tx.commit()
        with self.s.db.transaction() as tx:
            self.s.sources.invalidate(tx, run_id=self.s.identity.run_id, source_id=self.s.trigger_id,
                expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=self.s.now)
            tx.commit()
        before = self.f.facts()
        with self.s.db.transaction() as tx:
            with self.assertRaises(AdmissionDenied):
                service.register(tx, self.s.identity, prepared)
            with self.assertRaises(StorageError):
                tx.commit()
        self.assertEqual(self.f.facts(), before)

    async def test_full_request_result_and_sql_identity_cannot_be_replaced_by_output(self):
        outcome = await self.adopt()
        service = self.service()
        prepared = service.prepare(self.s.identity, outcome)
        for mutation in ("result_number", "request_and_result_number", "request_id", "protocol"):
            with self.subTest(mutation=mutation), self.s.db.transaction() as tx:
                row = tx.execute("SELECT request,result FROM model_attempts WHERE id=?", (outcome.attempt_id,)).fetchone()
                request, result = loads(row["request"]), loads(row["result"])
                if mutation == "protocol":
                    request["contract_version"] = result["contract_version"] = "model.v2"
                elif mutation == "request_id":
                    request["request_id"] = "different_original_request"
                else:
                    result["attempt_no"] += 1
                    if mutation == "request_and_result_number":
                        request["attempt_no"] += 1
                # Inject persistent corruption only inside a rolled-back test transaction.
                tx.execute("DROP TRIGGER immutable_attempt_identity")
                tx.execute("DROP TRIGGER immutable_model_attempt_result")
                tx.execute("UPDATE model_attempts SET request=?,result=? WHERE id=?",
                           (canonical_bytes(request).decode(), canonical_bytes(result).decode(), outcome.attempt_id))
                with self.assertRaises((AdmissionDenied, ContractError)):
                    service.register(tx, self.s.identity, prepared)
                with self.assertRaises(StorageError):
                    tx.commit()
        self.register(service, prepared)

    async def test_sql_guard_rejects_mixed_or_nonretired_original_without_service(self):
        outcome = await self.adopt()
        service = self.service()
        prepared = service.prepare(self.s.identity, outcome)
        with self.s.db.transaction() as tx:
            service.register(tx, self.s.identity, prepared)
            candidate = dict(tx.execute("SELECT * FROM role_candidates WHERE model_step_id=?",
                                        (outcome.model_step_id,)).fetchone())
        for mutation in ("old_protocol", "request_number", "result_number", "retirement"):
            before = self.f.facts()
            with self.subTest(mutation=mutation), self.s.db.transaction() as tx:
                row = tx.execute("SELECT request,result FROM model_attempts WHERE id=?", (outcome.attempt_id,)).fetchone()
                request, result = loads(row["request"]), loads(row["result"])
                if mutation == "retirement":
                    tx.execute("UPDATE model_attempts SET local_retirement_ref=NULL,local_finished_at=NULL WHERE id=?",
                               (outcome.attempt_id,))
                else:
                    tx.execute("DROP TRIGGER immutable_attempt_identity")
                    tx.execute("DROP TRIGGER immutable_model_attempt_result")
                    if mutation == "old_protocol":
                        request["contract_version"] = result["contract_version"] = "model.v2"
                    elif mutation == "request_number":
                        request["attempt_no"] += 1
                    else:
                        result["attempt_no"] += 1
                    tx.execute("UPDATE model_attempts SET request=?,result=? WHERE id=?",
                               (canonical_bytes(request).decode(), canonical_bytes(result).decode(), outcome.attempt_id))
                with self.assertRaisesRegex(sqlite3.IntegrityError, "Role candidate requires"):
                    tx.execute(f"INSERT INTO role_candidates({','.join(candidate)}) VALUES({','.join('?' for _ in candidate)})",
                               tuple(candidate.values()))
                with self.assertRaises(StorageError):
                    tx.commit()
            self.assertEqual(self.f.facts(), before)
        self.register(service, prepared)

    async def test_migration_is_atomic_and_preserves_original_history(self):
        outcome = await self.adopt(large=True)
        service = self.service()
        prepared = service.prepare(self.s.identity, outcome)
        before = self.f.facts()
        migrations = self.s.db._migrations()[:39]
        number, name, checksum, script = migrations[-1]
        for sql in (script.replace("CREATE TRIGGER", "SELECT * FROM injected_migration_error;\nCREATE TRIGGER", 1),
                    script + "\nSELECT * FROM injected_migration_error;"):
            with patch.object(self.s.db, "_migrations", return_value=[*migrations[:-1], (number, name, checksum, sql)]):
                with self.assertRaises(sqlite3.OperationalError):
                    self.s.db.initialize()
            self.assertEqual(self.f.facts(), before)
        with self.s.db.snapshot() as db:
            tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            original = {name: [tuple(row) for row in db.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')]
                        for name in tables if name != "schema_migrations"}
        self.assertEqual(self.s.db.initialize(), 39)
        with self.s.db.snapshot() as db:
            for name, rows in original.items():
                self.assertEqual([tuple(row) for row in db.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')], rows)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertIsInstance(self.register(service, prepared), StepCandidate)
        after = self.f.facts()
        self.assertEqual(self.s.db.initialize(), 39)
        self.assertEqual(self.f.facts(), after)


class OriginalRoleMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_native_candidate_and_mapping_survive_trigger_upgrade(self):
        import asyncio
        asyncio.get_running_loop().slow_callback_duration = 10
        original = SqliteDatabase._migrations
        f = legacy.OpenAIRoleCandidateTests()
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        with patch.object(SqliteDatabase, "_migrations", lambda db: original(db)[:38]):
            f.setUp()
        outcome = await f.adopt()
        decision = await f.role_service().load_role_decision(f.identity, outcome)
        group = await f.role_service().load_tool_group(f.identity, decision.group_ref)
        with f.db.snapshot() as db:
            tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            before = {name: [tuple(row) for row in db.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')]
                      for name in tables if name != "schema_migrations"}
        self.assertEqual(f.db.initialize(), 39)
        with patch("devflow.runtime.role_candidates.prepare_generic_role_output", side_effect=AssertionError("parse")), \
                patch.object(f.store, "publish_raw", side_effect=AssertionError("publish")), \
                patch.object(f.store, "read_internal", side_effect=AssertionError("read")):
            self.assertEqual(await f.role_service().load_role_decision(f.identity, outcome), decision)
            self.assertEqual(await f.role_service().load_tool_group(f.identity, decision.group_ref), group)
        with f.db.snapshot() as db:
            for name, rows in before.items():
                self.assertEqual([tuple(row) for row in db.execute(f'SELECT rowid,* FROM "{name}" ORDER BY rowid')], rows)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
