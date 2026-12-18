"""Real approved writes, dual SQLite stores, Windows handles and immutable evidence."""

import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import ContractError, loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.conversations.service import ConversationService
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import CatalogArtifactManagement, SqliteCatalogArtifactRegistry
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.health import HealthGate
from devflow.runtime.human import HumanWaitService
from devflow.runtime.inputs import InputService
from devflow.runtime.patches import NativePatchBinding, PatchJournal
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.runs.control import PauseCommand
from devflow.application.common.credentials import ProviderBinding
from devflow.workspaces.models import WorkspaceError
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes, digest
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.agent.test_human import compile_root


NOW = "2026-12-06T00:00:00Z"


def obj(properties, optional=()):
    return {"type": "object", "additionalProperties": False, "required": [key for key in properties if key not in optional],
            "properties": properties}


def text(maximum=128, nullable=False):
    return {"type": ["string", "null"] if nullable else "string", "maxLength": maximum}


class PatchFixture:
    def setup_patch(self, *, production_catalog=False):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.data, self.repo = root / "data", root / "repo"
        self.data.mkdir()
        self.repo.mkdir()
        (self.repo / "one.txt").write_bytes(b"original\n")
        (self.repo / "two.txt").write_bytes(b"second\n")
        self.lease = DataDirectoryLease(self.data).__enter__()
        self.addCleanup(self.lease.close)
        self.db = SqliteDatabase(self.data / "business.sqlite3")
        self.db.initialize()
        (self.data / "artifacts").mkdir()
        self.artifacts = SqliteArtifactRegistry(self.db)
        self.store = LocalArtifactStore(self.data / "artifacts", self.artifacts,
                                        catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        self.manager = CatalogArtifactManagement(self.db, self.store, owner_id="patch_test")

        def publish(value):
            publication = self.manager.prepare(canonical_bytes(value))
            with self.db.transaction() as tx:
                reference = self.manager.register(tx, publication, created_at=NOW)
                tx.commit()
                return reference

        def schema(document, name):
            document["$id"] = "urn:devflow:test:patch:" + name
            reference = publish(document)
            return {"schema_id": document["$id"], "sha256": reference["sha256"], "document_ref": reference}

        operation = obj({"path": text(1024), "operation": {"type": "string", "maxLength": 6, "enum": ["create", "modify", "delete"]},
                         "before": obj({"exists": {"type": "boolean"}, "sha256": text(64, True)}), "patch": text(65536)}, ("patch",))
        input_schema = schema(obj({"operations": {"type": "array", "minItems": 1, "maxItems": 100, "items": operation}}), "input")
        file = obj({"id": text(), "path": text(1024), "status": text(16), "evidence_ref": text(), "error_code": text(nullable=True)})
        output_schema = schema(obj({"data": obj({"change_set_id": text(), "status": text(16),
                                   "files": {"type": "array", "maxItems": 100, "items": file}}), "error_code": text(nullable=True)}), "output")
        evidence = publish({"kind": "trusted_patch_fixture"})
        definition = {"tool_id": "native.test_patch", "version": 1,
            "origin": {"kind": "native", "handler_key": "patch_test", "implementation_digest": "a" * 64},
            "description_ref": evidence, "input_schema": input_schema, "output_schema": output_schema,
            "required_capabilities": ["workspace_read", "workspace_write"], "effect_profile_ref": evidence,
            "permission_profile_ref": evidence, "recovery_class": "verifiable_write", "verifier_profile_ref": evidence,
            "execution_modes": ["controlled_local"], "cancellation": "cooperative",
            "limits": {"timeout_ms": 30000, "max_argument_bytes": 1048576, "max_result_bytes": 262144,
                       "max_artifact_bytes": 1048576, "max_items": 100}}
        self.tool = {"tool_id": definition["tool_id"], "version": 1, "definition_digest": digest(definition),
                     "definition_ref": publish(definition)}
        verified = self.manager.metadata.prepare_registration(self.tool)
        with self.db.transaction() as tx:
            self.manager.metadata.register(tx, verified, evidence_ref=evidence, created_at=NOW)
            self.manager.metadata.set_availability(tx, self.tool, expected_revision=1, status="enabled", evidence_ref=evidence, occurred_at=NOW)
            tx.commit()
        manifest = {"catalog_id": "patch_catalog", "version": 1, "tools": [self.tool]}
        catalog = {"catalog_id": "patch_catalog", "version": 1, "catalog_digest": digest(manifest), "manifest_ref": publish(manifest)}
        patch_binding = NativePatchBinding(canonical_bytes(self.tool), "patch_test", "a" * 64)
        if production_catalog:
            from devflow.runtime.native_patch_catalog import NativePatchCatalog
            self.manager = NativePatchCatalog(self.db, self.store)
            installed = self.manager.install(created_at=NOW)
            self.tool, catalog, patch_binding = installed.tool, installed.snapshot, installed.binding
            with self.db.transaction() as tx:
                self.manager.metadata.set_availability(tx, self.tool, expected_revision=1, status="enabled",
                    evidence_ref=catalog["manifest_ref"], occurred_at=NOW)
                tx.commit()
        observe = lambda path: WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=observe).create(name="workspace", root=str(self.repo))
        session = ConversationService(self.db).create_session(workspace_id=workspace["id"], title="session")
        provider = ProviderBinding("provider", 1, "openai", "openai.responses.v1", "https://example.invalid/v1", "credential")
        SqliteProviderConfigurations(self.db).register(provider, expected_version=None)
        self.runs = RunService(self.db, self.manager.metadata, observe_root=observe, patch_tools=(self.tool,))
        request = {"text": "Change two files", "execution_mode": "controlled_local", "model": {
            "provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1"},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                       "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60, "deadline_seconds": 600, "max_graph_steps": 30}}
        prepared = self.runs.prepare(session["id"], request, binding=provider, catalog=catalog,
            graph_version="patch-human-v2", state_schema_version=2, capabilities=frozenset({"workspace_read", "workspace_write"}))
        self.run = self.runs.create(session["id"], request, idempotency_key="create", prepared=prepared)
        self.health = HealthGate()
        self.health.finish_reconcile(0)
        self.scheduler = RunScheduler(self.db, self.health, self.lease, worker_id="worker")
        self.identity = self.scheduler.schedule(self.run["id"])
        self.source = self.store.publish_raw(self.run["id"], b'{"fixed_plan":"approved changes"}')
        with self.db.transaction() as tx:
            self.artifacts.register(tx, self.source, kind="fixed_plan", created_at=NOW)
            tx.commit()
        self.patch_binding = patch_binding
        self.journal = PatchJournal(self.scheduler, self.runs, self.manager.metadata, self.store, binding=self.patch_binding)
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store, bindings=(), patch=self.journal)
        self.human = HumanWaitService(self.scheduler, self.store)

    def arguments(self, paths=("one.txt", "two.txt")):
        operations = []
        for path in paths:
            content = (self.repo / path).read_bytes()
            operations.append({"path": path, "operation": "modify", "before": {"exists": True, "sha256": hashlib.sha256(content).hexdigest()},
                "patch": f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-{content.decode().strip()}\n+updated {path}\n"})
        return {"operations": operations}

    def prepare(self, arguments=None, call_id="patch"):
        return self.gateway.prepare(self.identity, call_id, self.tool, arguments or self.arguments(),
            based_input_seq=0, context_revision=0, source_ref=asdict(self.source.reference))

    async def approve(self, prepared, *, consume=True, decision="approve", expires_at=None):
        arguments = self.gateway.plan(prepared)
        doc = self.gateway._document(prepared)
        display = self.store.publish_projection(self.run["id"], canonical_bytes(doc["request"]["arguments"]),
            projection_rule_version=1, source_artifact_id=arguments.reference.artifact_id)
        with self.db.transaction() as tx:
            self.artifacts.register(tx, display, kind="test_review", created_at=NOW)
            tx.commit()
        review = {"tool_name": "apply_patch", "tool_version": 1, "arguments_hash": arguments.reference.sha256,
            "arguments_display": {"mode": "reference", "content_ref": asdict(display.reference)}, "cwd": ".",
            "execution_policy_digest": self.runs.configuration(self.run["id"])["execution_policy_digest"],
            "policy_summary": "Approved writes to the exact listed paths in controlled local mode.",
            "permissions": [{"capability": "filesystem_write", "scope": "paths", "paths": [item["path"] for item in doc["request"]["arguments"]["operations"]],
                             "description": "Exact patch targets"}], "redaction_policy_version": "test-v1"}
        request = self.journal.stage_approval(self.human, self.identity, doc["request"]["call_id"], request_id="approve_patch", review=review,
                                              expires_at=expires_at)
        async with open_checkpoint_store(self.data / "checkpoints.sqlite3") as saver:
            coordinator = GraphCoordinator(self.scheduler, lambda identity: DurableGraphAdapter(compile_root(saver, self.human), saver, identity), human=self.human)
            initial = {"identity": asdict(self.identity), "wait_request": asdict(request), "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}
            started = await coordinator.start(self.identity, "start", initial)
            prepared_wait = await coordinator.advance(started, "prepare")
            waiting = await coordinator.advance(prepared_wait, "enter")
            binding = waiting.waits[0].binding
            current = self.human.get(self.identity, binding)
            self.human.decide(self.identity, binding, {"decision": decision, "approval_revision": binding.revision,
                "expected_approval_version": current["version"], "expected_run_version": self.runs.get(self.run["id"])["version"]},
                idempotency_key="decision")
            if consume:
                await coordinator.resume(waiting, "consume", self.human.pending_intent(self.identity, binding))


@unittest.skipUnless(os.name == "nt", "Real Windows writes required")
class PatchGatewayTests(PatchFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_patch()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_actual_approval_consumption_precedes_journal_and_two_writes(self):
        prepared = self.prepare()
        await self.approve(prepared)
        original = WindowsWorkspace.write_file
        visits = []

        def write(workspace, expected, content):
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
                self.assertEqual(connection.execute("SELECT count(*) FROM patch_authorizations").fetchone()[0], 1)
                row = connection.execute("SELECT f.*,a.classification FROM file_changes f JOIN artifacts a ON a.id=f.before_ref WHERE f.path=?", (expected.path,)).fetchone()
                self.assertEqual((row["status"], row["classification"]), ("started", "restricted_raw"))
            with self.db.transaction() as tx:
                tx.execute("SELECT 1")
                tx.commit()
            visits.append(expected.path)
            return original(workspace, expected, content)

        with patch.object(WindowsWorkspace, "write_file", write):
            result = await self.gateway.execute(prepared)
            self.assertEqual(result.status, "succeeded")
            self.assertEqual(await self.gateway.execute(prepared), result)
        self.assertEqual(visits, ["one.txt", "two.txt"])
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"updated one.txt\n")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM change_sets").fetchone()[0], "applied")
            rows = connection.execute("SELECT before_ref FROM file_changes ORDER BY ordinal").fetchall()
        self.assertEqual(self.store.read_internal(self.artifacts.get_artifact(rows[0][0]).reference, run_id=self.run["id"]), b"original\n")
        original_arguments = self.gateway._document(prepared)["request"]["arguments"]
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store, bindings=(), patch=self.journal)
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("no replay")):
            self.assertEqual(await self.gateway.execute(self.prepare(original_arguments)), result)

    async def test_approval_without_consumption_cannot_write(self):
        prepared = self.prepare()
        await self.approve(prepared, consume=False)
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("no write")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result["kind"], "not_started")
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"original\n")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM change_sets").fetchone()[0], "failed")
            self.assertEqual([row[0] for row in connection.execute("SELECT status FROM file_changes")], ["not_applied", "not_applied"])

    async def test_changed_target_after_approval_is_known_not_applied(self):
        prepared = self.prepare()
        await self.approve(prepared)
        (self.repo / "one.txt").write_bytes(b"user edit\n")
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "failed")
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"user edit\n")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"second\n")
        with self.db.snapshot() as connection:
            self.assertEqual([row[0] for row in connection.execute("SELECT status FROM file_changes ORDER BY ordinal")], ["not_applied", "not_applied"])

    async def test_pause_and_guidance_after_first_file_preserve_whole_call(self):
        prepared = self.prepare()
        await self.approve(prepared)
        original = WindowsWorkspace.write_file
        visits = []

        def write(workspace, expected, content):
            result = original(workspace, expected, content)
            visits.append(expected.path)
            if len(visits) == 1:
                self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
                InputService(self.scheduler, self.store).guidance(self.run["id"], {"kind": "guidance", "text": "New instruction"}, idempotency_key="guide")
            return result

        with patch.object(WindowsWorkspace, "write_file", write):
            result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.adopted), ("succeeded", False))
        self.assertEqual(visits, ["one.txt", "two.txt"])

    async def test_cancel_after_first_file_records_partial_and_never_writes_second(self):
        prepared = self.prepare()
        await self.approve(prepared)
        original = WindowsWorkspace.write_file

        def write(workspace, expected, content):
            result = original(workspace, expected, content)
            self.gateway.stop_all()
            return result

        with patch.object(WindowsWorkspace, "write_file", write):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "cancelled")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM change_sets").fetchone()[0], "partial")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"second\n")

    async def test_result_commit_failure_stops_remaining_files_and_retains_unknown(self):
        prepared = self.prepare()
        await self.approve(prepared)
        with self.db.transaction() as tx:
            tx.execute("CREATE TRIGGER reject_file_result BEFORE UPDATE OF status ON file_changes "
                       "WHEN NEW.status='applied' BEGIN SELECT RAISE(ABORT,'result storage failure'); END")
            tx.commit()
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"updated one.txt\n")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"second\n")
        with self.db.snapshot() as connection:
            self.assertEqual([row[0] for row in connection.execute("SELECT status FROM file_changes ORDER BY ordinal")], ["started", "planned"])
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("no replay")):
            self.assertEqual(await self.gateway.execute(prepared), result)

    async def test_input_before_reservation_invalidates_planned_patch(self):
        prepared = self.prepare()
        await self.approve(prepared)
        InputService(self.scheduler, self.store).guidance(self.run["id"], {"kind": "guidance", "text": "Different task"}, idempotency_key="guide")
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("no write")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "cancelled")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM patch_authorizations").fetchone()[0], 0)
            rows = connection.execute("SELECT status,evidence_ref,not_dispatched_input_id FROM file_changes ORDER BY ordinal").fetchall()
            self.assertEqual([tuple(row) for row in rows], [("not_applied", None, result.result["input_id"])] * 2)
            self.assertEqual(connection.execute("SELECT status FROM change_sets").fetchone()[0], "failed")

    async def test_before_intent_storage_failure_never_writes_and_retains_slot(self):
        prepared = self.prepare()
        await self.approve(prepared)
        with self.db.transaction() as tx:
            tx.execute("CREATE TRIGGER reject_file_intent BEFORE UPDATE OF status ON file_changes "
                       "WHEN NEW.status='started' BEGIN SELECT RAISE(ABORT,'intent storage failure'); END")
            tx.commit()
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("no write")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"original\n")
        with self.db.snapshot() as connection:
            self.assertEqual([row[0] for row in connection.execute("SELECT status FROM file_changes")], ["planned", "planned"])
            self.assertIsNotNone(connection.execute("SELECT reservation_id FROM tool_calls").fetchone()[0])

    async def test_lost_real_postwrite_observation_is_unknown_and_never_replayed(self):
        prepared = self.prepare()
        await self.approve(prepared)
        original = WindowsWorkspace.write_file

        def write(workspace, expected, content):
            original(workspace, expected, content)
            raise RuntimeError("lost return after actual mutation")

        with patch.object(WindowsWorkspace, "write_file", write):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"updated one.txt\n")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"second\n")
        original_arguments = self.gateway._document(prepared)["request"]["arguments"]
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store, bindings=(), patch=self.journal)
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("no replay")):
            self.assertEqual(await self.gateway.execute(self.prepare(original_arguments)), result)

    async def test_postwrite_validation_failure_keeps_unknown_with_real_bytes(self):
        prepared = self.prepare()
        await self.approve(prepared)
        with patch("devflow.runtime.patches.validate_file_write_binding", side_effect=ContractError("unverified write result")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"updated one.txt\n")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"second\n")
        with self.db.snapshot() as connection:
            rows = connection.execute("SELECT status,evidence_ref FROM file_changes ORDER BY ordinal").fetchall()
            self.assertEqual([row[0] for row in rows], ["unknown", "not_applied"])
        evidence = self.artifacts.get_artifact(rows[0]["evidence_ref"])
        value = loads(self.store.read_internal(evidence.reference, run_id=self.run["id"]))
        self.assertEqual((value["reason"], value["result"]), ("adapter_result_unverified", None))

    async def test_missing_registered_before_image_fences_before_any_write(self):
        prepared = self.prepare()
        await self.approve(prepared)
        with self.db.snapshot() as connection:
            before_ref = connection.execute("SELECT before_ref FROM file_changes ORDER BY ordinal").fetchone()[0]
        self.store._path(before_ref).unlink()
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("no write")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"original\n")

    async def test_expired_consumed_approval_never_reserves(self):
        expires = datetime.now(timezone.utc) + timedelta(seconds=60)
        prepared = self.prepare()
        await self.approve(prepared, expires_at=expires.isoformat().replace("+00:00", "Z"))
        self.scheduler.clock = lambda: expires + timedelta(seconds=1)
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("no write")):
            result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.result["reason_code"]), ("denied", "PATCH_APPROVAL_NOT_CONSUMED"))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM patch_authorizations").fetchone()[0], 0)

    async def test_consumed_denial_never_authorizes_patch(self):
        prepared = self.prepare()
        await self.approve(prepared, decision="deny")
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("no write")):
            result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.result["reason_code"]), ("denied", "PATCH_APPROVAL_NOT_CONSUMED"))

    async def test_newer_unconsumed_revision_cannot_fall_back_to_previous_approval(self):
        prepared = self.prepare()
        await self.approve(prepared)
        with self.db.snapshot() as connection:
            proposal = connection.execute("SELECT review FROM human_proposals").fetchone()
            old = connection.execute("SELECT a.id,a.revision,p.binding_hash,i.id AS intent_id FROM approvals a "
                                     "JOIN human_proposals p USING(request_id) JOIN human_resume_intents i ON i.approval_id=a.id").fetchone()
        request = self.journal.stage_approval(self.human, self.identity, "patch", request_id="newer_review", review=loads(proposal["review"]))
        await self.human.prepare_wait(self.identity, request)
        with self.assertRaisesRegex(AdmissionDenied, "PATCH_APPROVAL_NOT_CONSUMED"):
            with self.db.transaction() as tx:
                self.journal.require_approval(tx, self.gateway._document(prepared))
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as tx:
                tx.execute("INSERT INTO patch_authorizations VALUES (?,?,?,?,?,?)",
                           ("patch", old["id"], old["revision"], old["binding_hash"], old["intent_id"], NOW))

    async def test_catalog_revocation_after_approval_cancels_before_reservation(self):
        prepared = self.prepare()
        await self.approve(prepared)
        evidence = self.manager.prepare(b'{"reason":"disabled after approval"}')
        with self.db.transaction() as tx:
            reference = self.manager.register(tx, evidence, created_at=NOW)
            tx.commit()
        with self.db.transaction() as tx:
            self.manager.metadata.set_availability(tx, self.tool, expected_revision=2, status="disabled",
                                                   evidence_ref=reference, occurred_at=NOW)
            tx.commit()
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("no write")):
            result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.result["reason_code"]), ("denied", "TOOL_AVAILABILITY_CHANGED"))

    async def test_replaced_workspace_root_cannot_reuse_consumed_approval(self):
        prepared = self.prepare()
        await self.approve(prepared)
        previous = self.repo.with_name("previous")
        self.repo.rename(previous)
        self.repo.mkdir()
        (self.repo / "one.txt").write_bytes(b"replacement\n")
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("no write")):
            result = await self.gateway.execute(prepared)
        self.assertEqual((result.status, result.result["reason_code"]), ("denied", "WORKSPACE_IDENTITY_CHANGED"))
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"replacement\n")
        self.assertEqual((previous / "one.txt").read_bytes(), b"original\n")

    async def test_real_adapter_postread_failure_preserves_unknown_file_and_slot(self):
        prepared = self.prepare()
        await self.approve(prepared)
        original = WindowsWorkspace.inspect_file
        inspections = 0

        def inspect(workspace, path):
            nonlocal inspections
            inspections += 1
            if inspections == 2:
                raise WorkspaceError("FILE_READ_FAILED", "Post-write read failed")
            return original(workspace, path)

        with patch.object(WindowsWorkspace, "inspect_file", inspect):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"updated one.txt\n")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"second\n")
        with self.db.snapshot() as connection:
            rows = connection.execute("SELECT status,evidence_ref FROM file_changes ORDER BY ordinal").fetchall()
            self.assertEqual([row[0] for row in rows], ["unknown", "not_applied"])
            self.assertEqual(connection.execute("SELECT status FROM change_sets").fetchone()[0], "unknown")
        evidence = self.artifacts.get_artifact(rows[0]["evidence_ref"])
        value = loads(self.store.read_internal(evidence.reference, run_id=self.run["id"]))
        self.assertEqual(value["result"]["status"], "unknown")
        self.assertEqual(value["reason"], "adapter_observation")

    async def test_deadline_after_first_file_stops_remaining_work(self):
        prepared = self.prepare()
        await self.approve(prepared)
        deadline = datetime.fromisoformat(self.runs.configuration(self.run["id"])["deadline_at"].replace("Z", "+00:00"))
        original = WindowsWorkspace.write_file

        def write(workspace, expected, content):
            result = original(workspace, expected, content)
            self.scheduler.clock = lambda: deadline + timedelta(seconds=1)
            return result

        with patch.object(WindowsWorkspace, "write_file", write):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "failed")
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"updated one.txt\n")
        self.assertEqual((self.repo / "two.txt").read_bytes(), b"second\n")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM change_sets").fetchone()[0], "partial")

    async def test_planned_file_cannot_skip_committed_intent(self):
        self.gateway.plan(self.prepare())
        with self.db.snapshot() as connection:
            file_id = connection.execute("SELECT id FROM file_changes ORDER BY ordinal").fetchone()[0]
        for update in ("status='started',started_at=?", "status='applied',finished_at=?,evidence_ref='missing'"):
            with self.subTest(update=update), self.assertRaises(sqlite3.IntegrityError):
                with self.db.transaction() as tx:
                    tx.execute(f"UPDATE file_changes SET {update} WHERE id=?", (NOW, file_id))

    async def test_create_delete_and_utf16_modify_use_registered_exact_images(self):
        original = b"\xff\xfe" + "original\r\n".encode("utf-16-le")
        (self.repo / "one.txt").write_bytes(original)
        arguments = {"operations": [
            {"path": "one.txt", "operation": "modify", "before": {"exists": True, "sha256": hashlib.sha256(original).hexdigest()},
             "patch": "--- a/one.txt\n+++ b/one.txt\n@@ -1 +1 @@\n-original\n+changed\n"},
            {"path": "two.txt", "operation": "delete", "before": {"exists": True, "sha256": hashlib.sha256(b"second\n").hexdigest()}},
            {"path": "new.txt", "operation": "create", "before": {"exists": False, "sha256": None},
             "patch": "--- /dev/null\n+++ b/new.txt\n@@ -0,0 +1 @@\n+new file\n"}]}
        prepared = self.prepare(arguments)
        await self.approve(prepared)
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"\xff\xfe" + "changed\r\n".encode("utf-16-le"))
        self.assertFalse((self.repo / "two.txt").exists())
        self.assertEqual((self.repo / "new.txt").read_bytes(), b"new file\n")
        with self.db.snapshot() as connection:
            rows = connection.execute("SELECT before_ref,after_ref,status FROM file_changes ORDER BY ordinal").fetchall()
            self.assertEqual([row["status"] for row in rows], ["applied"] * 3)
        self.assertIsNone(rows[1]["after_ref"])
        self.assertIsNone(rows[2]["before_ref"])
        before = self.artifacts.get_artifact(rows[0]["before_ref"])
        self.assertEqual(self.store.read_internal(before.reference, run_id=self.run["id"]), original)
