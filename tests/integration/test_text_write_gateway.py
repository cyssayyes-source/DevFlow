"""Named text tools consume original native authority, approvals and file journal."""

import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import ContractError, loads
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.context.meter import ByteEstimatePolicy
from tests.support.conversations import conversation_service
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.health import HealthGate
from devflow.runtime.human import HumanWaitService
from devflow.runtime.owners import BackendOwner
from devflow.runtime.patches import PatchJournal
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.context.ports import CapacityPolicy
from devflow.application.common.credentials import ProviderBinding
from devflow.application.models.ports import ModelBinding
from devflow.application.common.errors import IdempotencyConflict
from devflow.workspaces.models import WorkspaceError
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.text_patch_catalog import NativeTextPatchCatalog
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.text_write import TextWritePreflight
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.agent.test_human import compile_root


@unittest.skipUnless(os.name == "nt", "Real native confirmation, consumed approval and Windows writes")
class TextWriteGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.data, self.repo = root / "data", root / "repo"
        self.data.mkdir()
        self.repo.mkdir()
        (self.repo / "existing.txt").write_bytes(b"\xef\xbb\xbfold old\r\n")
        self.lease = DataDirectoryLease(self.data).__enter__()
        self.addCleanup(self.lease.close)
        self.db = SqliteDatabase(self.data / "business.sqlite3")
        self.db.initialize()
        (self.data / "artifacts").mkdir()
        self.artifacts = SqliteArtifactRegistry(self.db)
        self.store = LocalArtifactStore(self.data / "artifacts", self.artifacts,
            catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        self.health = HealthGate()
        self.health.finish_reconcile(0)
        self.now = datetime.now(timezone.utc)
        self.manager = NativeTextPatchCatalog(self.db, self.store)
        self.installed = self.manager.install(created_at=self.now.isoformat())
        for tool in self.installed.tools.values():
            with self.db.transaction() as tx:
                self.manager.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                    evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=self.now.isoformat())
                tx.commit()
        observe = lambda path: WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=observe).create(name="Text workspace", root=str(self.repo))
        session = conversation_service(self.db).create_session(workspace_id=workspace["id"], title="Text writes")
        binding = ProviderBinding("text_writer", 1, "openai", "openai.responses.v1", "https://example.invalid/v1", "unused")
        SqliteProviderConfigurations(self.db).register(binding, expected_version=None)
        self.runs = RunService(self.db, self.manager.metadata, observe_root=observe, health=self.health,
            patch_tools=tuple(self.installed.tools.values()))
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.data / "checkpoints.sqlite3"))
        probe = WindowsBackendProcessProbe()
        self.addCleanup(probe.close)
        backend = BackendOwner(self.db, self.lease, self.saver, probe, worker_id="text_writer", instance_id="text_backend")
        backend.register(now=self.now)
        self.scheduler = RunScheduler(self.db, self.health, self.lease, worker_id=backend.worker_id, owner=backend)
        model = {"provider_id": "openai", "model_id": "unused", "api_profile": "openai.responses.v1",
            "config_version": 1, "adapter_version": "text-tests-v1", "capability_version": "text-only-v1"}
        profile = FrozenRunProfile.create(profile_id="text_patch", profile_version=1, provider_binding=binding,
            model_binding=ModelBinding(binding.endpoint, binding.credential_ref, model), catalog=self.installed.snapshot,
            actor_tools=tuple(self.installed.tools.items()), capabilities=frozenset({"workspace_read", "workspace_write"}),
            graph_version="text-patch-test-v1", state_schema_version=1, max_tool_calls=1,
            max_output_tokens=1000, timeout_seconds=10, streaming=False,
            capacity=CapacityPolicy(100000, 90000, 1000, 1000),
            estimate_policy=ByteEstimatePolicy(sha256(canonical_bytes(model)).hexdigest(), "text-tests-v1", 1, 1024, 32, 64),
            requirements=PlanRequirements(frozenset({"explain"}), (AcceptanceCriterion("coherent", "semantic", "original_request"),),
                frozenset(), frozenset(), 4), loop_policy=LoopPolicy("text-tests", 1, 20, 3, 3, 3, 3, 3, 3))
        intents = RunCreationIntentService(self.runs, TrustedRunProfiles((profile,)), backend)
        request = {"text": "Write exactly the reviewed files", "execution_mode": "controlled_local",
            "model": {"provider_id": "openai", "model_id": "unused", "api_profile": "openai.responses.v1", "configuration_ref": "text_writer"},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60, "deadline_seconds": 600, "max_graph_steps": 30}}
        intent = intents.prepare(session["id"], request, idempotency_key="create", confirmation_scope="native_document")
        self.run = intents.confirm(intent.id, digest=intent.sha256, confirmation_scope="native_document", confirmation_id="confirmed_once")
        self.identity = self.scheduler.schedule(self.run["id"])
        self.source = self.store.publish_raw(self.run["id"], b'{"plan":"exact named text mutation"}')
        with self.db.transaction() as tx:
            self.artifacts.register(tx, self.source, kind="fixed_plan", created_at=self.now.isoformat())
            self.scheduler.authorize_run(tx, self.run["id"], require_native=True)
            tx.commit()
        self.journal = PatchJournal(self.scheduler, self.runs, self.manager.metadata, self.store,
            binding=self.installed.bindings[0], additional_bindings=self.installed.bindings[1:])
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store,
            bindings=(), patch=self.journal)
        self.human = HumanWaitService(self.scheduler, self.store)
        self.addAsyncCleanup(self.cleanup_gateway)

    async def cleanup_gateway(self):
        self.gateway.signal_stop(self.identity)
        await self.gateway.drain()

    def arguments(self, operation, **changes):
        value = ({"path": "new.txt", "mode": "create", "content": "created\n",
            "before": {"exists": False, "sha256": None}, "encoding": "utf-8", "newline": "lf"}
            if operation == "write_file" else {"path": "existing.txt", "old_text": "old", "new_text": "new",
                "expected_sha256": sha256((self.repo / "existing.txt").read_bytes()).hexdigest(), "expected_matches": 2})
        return {**value, **changes}

    def prepare(self, operation, arguments=None, call_id="text"):
        return self.gateway.prepare(self.identity, call_id, self.installed.tools[operation], arguments or self.arguments(operation),
            based_input_seq=0, context_revision=0, source_ref=asdict(self.source.reference))

    def review(self, prepared, *, wrong_name=False):
        arguments = self.gateway.plan(prepared)
        doc = self.gateway._document(prepared)
        publication = self.store.publish_projection(self.run["id"], canonical_bytes(doc["request"]["arguments"]),
            projection_rule_version=1, source_artifact_id=arguments.reference.artifact_id)
        with self.db.transaction() as tx:
            self.artifacts.register(tx, publication, kind="test_review", created_at=self.now.isoformat())
            tx.commit()
        operation, paths = self.journal.approval_details(doc["request"])
        review = {"tool_name": "apply_patch" if wrong_name else operation,
            "tool_version": self.installed.tools[operation]["version"],
            "arguments_hash": arguments.reference.sha256,
            "arguments_display": {"mode": "reference", "content_ref": asdict(publication.reference)}, "cwd": ".",
            "execution_policy_digest": doc["config"]["execution_policy_digest"],
            "policy_summary": "Write the exact reviewed named operation and paths.",
            "permissions": [{"capability": "filesystem_write", "scope": "paths", "paths": list(paths),
                "description": "Exact text targets"}], "redaction_policy_version": "text-test-v1"}
        return arguments, review

    async def approve(self, prepared, *, consume=True, wrong_name=False):
        _, review = self.review(prepared, wrong_name=wrong_name)
        request = self.journal.stage_approval(self.human, self.identity, "text", request_id="approve_text", review=review)
        coordinator = GraphCoordinator(self.scheduler,
            lambda identity: DurableGraphAdapter(compile_root(self.saver, self.human), self.saver, identity), human=self.human)
        self.addAsyncCleanup(self.cleanup_coordinator, coordinator)
        initial = {"identity": asdict(self.identity), "wait_request": asdict(request),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}
        started = await coordinator.start(self.identity, "start", initial)
        preparing = await coordinator.advance(started, "prepare")
        waiting = await coordinator.advance(preparing, "enter")
        binding = waiting.waits[0].binding
        current = self.human.get(self.identity, binding)
        self.human.decide(self.identity, binding, {"decision": "approve", "approval_revision": binding.revision,
            "expected_approval_version": current["version"], "expected_run_version": self.runs.get(self.run["id"])["version"]},
            idempotency_key="decision")
        if consume:
            await coordinator.resume(waiting, "consume", self.human.pending_intent(self.identity, binding))

    async def cleanup_coordinator(self, coordinator):
        coordinator.signal_stop(self.identity)
        await coordinator.drain_run(self.identity)

    def images(self):
        with self.db.snapshot() as connection:
            return connection.execute("SELECT * FROM file_changes").fetchone()

    def image(self, reference_id):
        return self.store.read_internal(self.artifacts.get_artifact(reference_id).reference, run_id=self.run["id"])

    async def test_create_preserves_named_request_and_journals_before_actual_write(self):
        arguments = self.arguments("write_file")
        prepared = self.prepare("write_file", arguments)
        self.assertFalse((self.repo / "new.txt").exists())
        await self.approve(prepared)
        write = WindowsWorkspace.write_file
        def checked(workspace, expected, content):
            row = self.images()
            self.assertEqual((row["status"], row["before_ref"]), ("started", None))
            self.assertEqual(self.image(row["after_ref"]), b"created\n")
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM patch_authorizations").fetchone()[0], 1)
                request = loads(connection.execute("SELECT request FROM tool_calls").fetchone()[0])
                self.assertEqual(request["arguments"], arguments)
                self.assertEqual(request["patch_operation"], "write_file")
                self.assertEqual(request["tool"], self.installed.tools["write_file"])
            return write(workspace, expected, content)
        with patch.object(WindowsWorkspace, "write_file", checked):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        self.assertEqual((self.repo / "new.txt").read_bytes(), b"created\n")
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("No repeated mutation")), \
             patch.object(TextWritePreflight, "write_file", side_effect=AssertionError("No repeated preflight")):
            self.assertEqual(await self.gateway.execute(self.prepare("write_file", arguments)), result)

    async def test_edit_preserves_bom_crlf_match_count_and_original_images(self):
        original = (self.repo / "existing.txt").read_bytes()
        prepared = self.prepare("edit_file")
        doc = self.gateway._document(prepared)
        self.assertEqual(doc["patch_manifest"]["preflight"], {"operation": "edit_file", "profile": "exact-text-images-v1",
            "schema_version": 1, "expected_matches": 2})
        await self.approve(prepared)
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        self.assertEqual((self.repo / "existing.txt").read_bytes(), b"\xef\xbb\xbfnew new\r\n")
        self.assertEqual(self.image(self.images()["before_ref"]), original)
        self.assertEqual(self.image(self.images()["after_ref"]), b"\xef\xbb\xbfnew new\r\n")

    async def test_unconsumed_approval_and_wrong_named_review_never_write(self):
        prepared = self.prepare("write_file")
        with self.assertRaisesRegex(AdmissionDenied, "APPROVAL_REVIEW_MISMATCH"):
            await self.approve(prepared, wrong_name=True)
        await self.approve(prepared, consume=False)
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("No unconsumed write")):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.result["kind"], "not_started")
        self.assertFalse((self.repo / "new.txt").exists())
        self.assertEqual(self.images()["status"], "not_applied")

    async def test_post_approval_concurrent_edit_is_known_not_applied(self):
        prepared = self.prepare("edit_file")
        await self.approve(prepared)
        (self.repo / "existing.txt").write_bytes(b"user changed file\n")
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "failed")
        self.assertEqual(self.images()["status"], "not_applied")
        self.assertEqual((self.repo / "existing.txt").read_bytes(), b"user changed file\n")

    async def test_post_write_fault_keeps_unknown_claim_and_never_replays(self):
        arguments = self.arguments("write_file")
        prepared = self.prepare("write_file", arguments)
        await self.approve(prepared)
        write = WindowsWorkspace.write_file
        def unknown_after_write(workspace, expected, content):
            write(workspace, expected, content)
            raise RuntimeError("Injected after actual mutation")
        with patch.object(WindowsWorkspace, "write_file", unknown_after_write) as mutation:
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "unknown")
        self.assertEqual((self.repo / "new.txt").read_bytes(), b"created\n")
        with patch.object(WindowsWorkspace, "write_file", side_effect=AssertionError("No unknown replay")):
            self.assertEqual(await self.gateway.execute(self.prepare("write_file", arguments)), result)
        self.gateway.signal_stop(self.identity)
        self.assertFalse(await self.gateway.drain_run(self.identity))
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    def test_refused_preconditions_scope_matches_and_conflicting_original_arguments(self):
        for operation, arguments in (("write_file", self.arguments("write_file", path=".env")),
                ("edit_file", self.arguments("edit_file", expected_matches=1)),
                ("edit_file", self.arguments("edit_file", expected_matches=True)),
                ("write_file", self.arguments("write_file", mode="replace"))):
            with self.subTest(operation=operation, arguments=arguments), self.assertRaises((AdmissionDenied, ContractError, WorkspaceError)):
                self.prepare(operation, arguments)
        prepared = self.prepare("write_file")
        self.gateway.plan(prepared)
        with self.assertRaises(IdempotencyConflict):
            self.prepare("write_file", self.arguments("write_file", content="different\n"))
        with self.assertRaises(IdempotencyConflict):
            self.prepare("edit_file")
        self.assertFalse((self.repo / "new.txt").exists())
        self.assertEqual((self.repo / "existing.txt").read_bytes(), b"\xef\xbb\xbfold old\r\n")

    def stage_direct(self, arguments, review, *, request_id="direct", call_id="text", identity=None):
        return self.human.stage_approval(identity or self.identity, request_id=request_id, call_id=call_id,
            arguments_ref=arguments.reference, review=review, based_input_seq=0, context_revision=0)

    def test_internal_approval_rejects_unbound_name_version_call_and_arguments(self):
        arguments, review = self.review(self.prepare("write_file"))
        for changes in ({"tool_name": "edit_file"}, {"tool_name": "invented"}, {"tool_version": 99}, {"tool_version": 1.0}):
            with self.subTest(changes=changes), self.assertRaises((AdmissionDenied, ValueError)):
                self.stage_direct(arguments, {**review, **changes})
        with self.assertRaisesRegex(AdmissionDenied, "APPROVAL_CALL_REQUIRED"):
            self.stage_direct(arguments, review, call_id="missing")
        replacement = self.store.publish_raw(self.run["id"], canonical_bytes(self.arguments("write_file", content="unreviewed\n")))
        with self.db.transaction() as tx:
            self.artifacts.register(tx, replacement, kind="other_arguments", created_at=self.now.isoformat())
            tx.commit()
        display = self.store.publish_projection(self.run["id"], self.store.read_internal(replacement.reference, run_id=self.run["id"]),
            projection_rule_version=1, source_artifact_id=replacement.reference.artifact_id)
        with self.db.transaction() as tx:
            self.artifacts.register(tx, display, kind="other_review", created_at=self.now.isoformat())
            tx.commit()
        with self.assertRaisesRegex(AdmissionDenied, "APPROVAL_CALL_MISMATCH"):
            self.stage_direct(replacement, {**review, "arguments_hash": replacement.reference.sha256,
                "arguments_display": {"mode": "reference", "content_ref": asdict(display.reference)}})
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM human_proposals").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls WHERE reservation_id IS NOT NULL").fetchone()[0], 0)
        self.assertFalse((self.repo / "new.txt").exists())

    def test_internal_approval_rechecks_revocation_and_preserves_original_receipt(self):
        arguments, review = self.review(self.prepare("write_file"))
        original = self.stage_direct(arguments, review)
        tool = self.installed.tools["write_file"]
        with self.db.transaction() as tx:
            self.manager.metadata.set_availability(tx, tool, expected_revision=2, status="disabled",
                evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=self.now.isoformat())
            tx.commit()
        self.assertEqual(self.stage_direct(arguments, review), original)
        with self.assertRaisesRegex(AdmissionDenied, "TOOL_AVAILABILITY_CHANGED"):
            self.stage_direct(arguments, review, request_id="after_disable")

    def test_internal_approval_checks_availability_again_after_external_preparation(self):
        arguments, review = self.review(self.prepare("write_file"))
        publish = self.store.publish_raw
        def revoked_between_prepare_and_commit(run_id, content):
            publication = publish(run_id, content)
            with self.db.transaction() as tx:
                self.manager.metadata.set_availability(tx, self.installed.tools["write_file"], expected_revision=2,
                    status="revoked", evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=self.now.isoformat())
                tx.commit()
            return publication
        with patch.object(self.store, "publish_raw", revoked_between_prepare_and_commit):
            with self.assertRaisesRegex(AdmissionDenied, "TOOL_AVAILABILITY_CHANGED"):
                self.stage_direct(arguments, review)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM human_proposals").fetchone()[0], 0)
        self.assertFalse((self.repo / "new.txt").exists())


if __name__ == "__main__":
    unittest.main()
