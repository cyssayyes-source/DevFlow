"""New observations use original confirmation, lease, reservation and result facts."""

import asyncio
from dataclasses import asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from contracts.validation import ContractError, loads
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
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
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.health import HealthGate
from devflow.runtime.models import ModelGateway
from devflow.runtime.observation_catalog import NativeObservationCatalog
from devflow.runtime.observation_gateway import ObservationGateway
from devflow.runtime.owners import BackendOwner
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactError, ArtifactRef
from devflow.context.ports import CapacityPolicy
from devflow.application.common.credentials import ProviderBinding
from devflow.application.runs.graph import GraphIdentity
from devflow.application.models.ports import ModelBinding
from devflow.workspaces.models import WorkspaceError
from devflow.runtime.run_authorization_service import RunAuthorizationService
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunCreationError, RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.directory_search import DirectorySearchTools
from devflow.tools.native_types import NativeObservation
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace and registered original backend")
class ObservationGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.data, self.repo = base / "data", base / "repo"
        self.data.mkdir()
        self.repo.mkdir()
        (self.repo / "one.txt").write_bytes(b"original")
        (self.repo / "two.txt").write_bytes(b"second")
        (self.repo / ".env").write_bytes(b"not authorized")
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
        self.manager = NativeObservationCatalog(self.db, self.store)
        self.catalog = self.manager.install(created_at=self.now.isoformat())
        self.tool = self.catalog.tools["native.list_directory"]
        with self.db.transaction() as tx:
            self.manager.metadata.set_availability(tx, self.tool, expected_revision=1,
                status="enabled", evidence_ref=self.catalog.snapshot["manifest_ref"], occurred_at=self.now.isoformat())
            tx.commit()
        observe = lambda path: WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=observe).create(name="Observed workspace", root=str(self.repo))
        session = conversation_service(self.db).create_session(workspace_id=workspace["id"], title="Observation")
        binding = ProviderBinding("observer", 1, "openai", "openai.responses.v1", "https://example.invalid/v1", "unused")
        SqliteProviderConfigurations(self.db).register(binding, expected_version=None)
        self.runs = RunService(self.db, self.manager.metadata, observe_root=observe, health=self.health)
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.data / "checkpoints.sqlite3"))
        self.probe = WindowsBackendProcessProbe()
        self.addCleanup(self.probe.close)
        backend = BackendOwner(self.db, self.lease, self.saver, self.probe,
            worker_id="observation_worker", instance_id="observation_backend")
        backend.register(now=self.now)
        self.scheduler = RunScheduler(self.db, self.health, self.lease, worker_id=backend.worker_id, owner=backend)
        model = {"provider_id": "openai", "model_id": "unused", "api_profile": "openai.responses.v1",
            "config_version": 1, "adapter_version": "observation-tests-v1", "capability_version": "text-only-v1"}
        profile = FrozenRunProfile.create(profile_id="observations", profile_version=1, provider_binding=binding,
            model_binding=ModelBinding(binding.endpoint, binding.credential_ref, model), catalog=self.catalog.snapshot,
            actor_tools=(("list_directory", self.tool),), capabilities=frozenset({"workspace_read"}),
            graph_version="observation-test-v1", state_schema_version=1, max_tool_calls=1,
            max_output_tokens=1000, timeout_seconds=10, streaming=False,
            capacity=CapacityPolicy(100000, 90000, 1000, 1000),
            estimate_policy=ByteEstimatePolicy(sha256(canonical_bytes(model)).hexdigest(), "observation-tests-v1", 1, 1024, 32, 64),
            requirements=PlanRequirements(frozenset({"explain"}), (AcceptanceCriterion("coherent", "semantic", "original_request"),),
                frozenset(), frozenset(), 4), loop_policy=LoopPolicy("observation-tests", 1, 20, 3, 3, 3, 3, 3, 3))
        self.intents = RunCreationIntentService(self.runs, TrustedRunProfiles((profile,)), backend)
        request = {"text": "List the authorized directory", "execution_mode": "controlled_local",
            "model": {"provider_id": "openai", "model_id": "unused", "api_profile": "openai.responses.v1", "configuration_ref": "observer"},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60, "deadline_seconds": 600, "max_graph_steps": 30}}
        self.intent = self.intents.prepare(session["id"], request, idempotency_key="create", confirmation_scope="native_document")
        self.run = self.intents.confirm(self.intent.id, digest=self.intent.sha256,
            confirmation_scope="native_document", confirmation_id="confirmed_once")
        self.identity = self.scheduler.schedule(self.run["id"])
        self.source = self.store.publish_raw(self.run["id"], b'{"plan":"list directory"}')
        with self.db.transaction() as tx:
            self.artifacts.register(tx, self.source, kind="fixed_plan", created_at=self.now.isoformat())
            self.scheduler.authorize_run(tx, self.run["id"], require_native=True)
            tx.commit()
        self.observations = ObservationGateway(self.scheduler, self.runs, self.manager.metadata,
            self.store, bindings=self.catalog.bindings)
        self.gateway = self.make_gateway()
        self.addAsyncCleanup(self.cleanup_gateway)

    def make_gateway(self, hooks=()):
        return ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store,
            bindings=(), observations=self.observations, hooks=hooks)

    async def cleanup_gateway(self):
        self.gateway.signal_stop(self.identity)
        await self.gateway.drain()

    def prepare(self, call_id="list", **arguments):
        return self.gateway.prepare(self.identity, call_id, self.tool,
            {"path": ".", "max_depth": 2, "max_entries": 10, **arguments}, based_input_seq=0,
            context_revision=0, source_ref=asdict(self.source.reference))

    def result_data(self, result):
        return loads(self.store.read_internal(ArtifactRef(**result.result["data_ref"]), run_id=self.run["id"]))["data"]

    def revoke(self):
        def forbidden(*args):
            raise AssertionError("No model or graph execution in observation test")
        coordinator = GraphCoordinator(self.scheduler, forbidden)
        models = ModelGateway(self.db, self.scheduler, self.store, forbidden, source_check=forbidden, checkpoint_check=forbidden)
        cancellation = RunCancellationService(self.scheduler, self.store, coordinator=coordinator,
            models=models, tools=self.gateway, projection_policy=ApprovalRedactionPolicy("observation-tests", 1))
        return RunAuthorizationService(self.intents, cancellation).revoke(self.intent.id, digest=self.intent.sha256,
            confirmation_scope="native_document", expected_run_version=self.runs.get(self.run["id"])["version"],
            idempotency_key="withdraw")

    async def test_real_confirmation_reservation_result_replay_and_cursor(self):
        original = DirectorySearchTools.list_directory
        visits = []
        def observe(native, arguments):
            with self.db.snapshot() as reader:
                row = reader.execute("SELECT operation,status,reservation_id,invocation FROM tool_calls WHERE status='started'").fetchone()
                self.assertEqual(tuple(row[:2]), ("observe", "started"))
                self.assertIsNotNone(row[2])
                self.assertEqual(loads(row[3])["tool"], self.tool)
            with self.db.transaction() as tx:
                tx.execute("SELECT 1")
                tx.commit()
            visits.append(arguments)
            return original(native, arguments)
        with patch.object(DirectorySearchTools, "list_directory", observe):
            prepared = self.prepare(max_entries=1)
            first = await self.gateway.execute(prepared)
            self.assertEqual(first.status, "succeeded")
            self.assertTrue(first.adopted)
            self.assertEqual(await self.gateway.execute(prepared), first)
            second = await self.gateway.execute(self.prepare("next", max_entries=1, cursor=self.result_data(first)["next_cursor"]))
        self.assertEqual(len(visits), 2)
        self.assertEqual({entry["path"] for result in (first, second) for entry in self.result_data(result)["entries"]}, {"one.txt", "two.txt"})
        self.assertIsNone(self.result_data(second)["next_cursor"])
        self.assertEqual(self.result_data(first)["coverage"]["excluded_entries"], 1)
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_observations WHERE adopted=1").fetchone()[0], 2)
            self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE type='tool.completed'").fetchone()[0], 2)
            self.assertEqual(reader.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
        self.assertEqual((self.repo / "one.txt").read_bytes(), b"original")

    async def test_revoked_definition_and_native_authorization_never_dispatch(self):
        prepared = self.prepare()
        with self.db.transaction() as tx:
            self.manager.metadata.set_availability(tx, self.tool, expected_revision=2, status="revoked",
                evidence_ref=self.catalog.snapshot["manifest_ref"], occurred_at=self.now.isoformat())
            tx.commit()
        with patch.object(DirectorySearchTools, "list_directory", side_effect=AssertionError("No revoked call")):
            with self.assertRaisesRegex(AdmissionDenied, "TOOL_AVAILABILITY_CHANGED"):
                await self.gateway.execute(prepared)
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
        self.revoke()
        with self.assertRaises(AdmissionDenied):
            await self.gateway.execute(prepared)
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM run_authorization_revocations").fetchone()[0], 1)
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    async def test_unknown_result_is_not_replayed_and_retains_original_slot(self):
        prepared = self.prepare()
        with patch.object(DirectorySearchTools, "list_directory", return_value=NativeObservation({"entries": []}, {})) as observe:
            result = await self.gateway.execute(prepared)
            self.assertEqual(result.status, "unknown")
            self.assertEqual(await self.gateway.execute(prepared), result)
            observe.assert_called_once()
        blocked = await self.gateway.execute(self.prepare("another"))
        self.assertEqual((blocked.status, blocked.result["kind"], blocked.result["reason_code"]),
            ("denied", "not_started", "TOOL_CALL_UNSETTLED"))
        self.gateway.signal_stop(self.identity)
        self.assertFalse(await self.gateway.drain_run(self.identity))
        self.assertIn((self.identity, self.catalog.bindings[0].tool), self.observations._observers)
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    async def test_repeated_cancellation_joins_original_observer_before_retirement(self):
        entered, release = threading.Event(), threading.Event()
        original = DirectorySearchTools.list_directory
        def held(native, arguments):
            entered.set()
            if not release.wait(20):
                raise AssertionError("Test observer was not released")
            return original(native, arguments)
        with patch.object(DirectorySearchTools, "list_directory", held):
            task = asyncio.create_task(self.gateway.execute(self.prepare()))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 15))
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                self.gateway.signal_stop(self.identity)
                self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0))
                self.assertFalse(task.done())
            finally:
                release.set()
                result = await asyncio.gather(task, return_exceptions=True)
            self.assertIsInstance(result[0], asyncio.CancelledError)
        self.assertTrue(await self.gateway.drain_run(self.identity))
        self.assertEqual(self.gateway.result(self.identity, "list").status, "cancelled")
        self.assertNotIn((self.identity, self.catalog.bindings[0].tool), self.observations._observers)

    def test_unsupported_scope_exact_counters_and_foreign_dependencies_refuse(self):
        for arguments in ({"path": ".env"}, {"path": "../outside"}, {"max_depth": 1.0}, {"max_entries": True}):
            with self.subTest(arguments=arguments), self.assertRaises((AdmissionDenied, ContractError, ValueError, WorkspaceError)):
                self.prepare(**arguments)
        with self.assertRaisesRegex(ValueError, "original Gateway"):
            ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store, bindings=(),
                observations=self.observations, workspace_factory=lambda path: WindowsWorkspace(path))
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)

    def test_missing_original_source_faults_shared_health_before_any_plan(self):
        self.store._path(self.source.reference.artifact_id).unlink()
        with self.assertRaises(ArtifactError):
            self.prepare()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.gateway._closed)
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    def test_capacity_refuses_before_plan_and_does_not_call_observer_factory(self):
        for index in range(1024):
            identity = GraphIdentity(f"bounded_{index}", f"thread_{index}", 1, "observation-test-v1", 1)
            self.observations._observers[(identity, self.catalog.bindings[0].tool)] = None
        with patch.object(DirectorySearchTools, "list_directory", side_effect=AssertionError("No full-capacity call")):
            with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_CAPACITY"):
                self.prepare()
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_corrupt_original_configuration_closes_shared_health(self):
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_run_configuration")
            tx.execute("UPDATE run_configurations SET config_hash=? WHERE run_id=?", ("a" * 64, self.run["id"]))
            tx.commit()
        with self.assertRaisesRegex(RunCreationError, "RUN_CONFIGURATION_CORRUPT"):
            self.prepare()
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.gateway._closed)
        self.assertEqual(self.observations._observers, {})

    def test_foreign_graph_identity_cannot_consume_preflight_capacity(self):
        for changes in ({"graph_thread_id": "foreign_thread"}, {"execution_epoch": self.identity.execution_epoch + 1},
                {"graph_version": "foreign-version"}, {"state_schema_version": self.identity.state_schema_version + 1}):
            with self.subTest(changes=changes), self.assertRaises(AdmissionDenied):
                self.gateway.prepare(replace(self.identity, **changes), "foreign", self.tool,
                    {"path": ".", "max_depth": 1, "max_entries": 10}, based_input_seq=0,
                    context_revision=0, source_ref=asdict(self.source.reference))
            self.assertEqual(self.observations._observers, {})
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_stop_during_preflight_cannot_add_a_slot(self):
        prepare = self.observations.prepare
        def stopped(*args, **kwargs):
            document = prepare(*args, **kwargs)
            self.gateway.signal_stop(self.identity)
            return document
        with patch.object(self.observations, "prepare", stopped), self.assertRaises(AdmissionDenied):
            self.prepare()
        self.assertEqual(self.observations._observers, {})

    def test_missing_run_and_foreign_source_refuse_without_closing_other_runs(self):
        missing = GraphIdentity("missing", "missing_thread", 1, "observation-test-v1", 1)
        arguments = {"path": ".", "max_depth": 1, "max_entries": 10}
        with self.assertRaises(RunCreationError):
            self.gateway.prepare(missing, "missing", self.tool, arguments, based_input_seq=0,
                context_revision=0, source_ref=asdict(self.source.reference))
        reference = asdict(self.source.reference)
        reference["artifact_id"] = "missing_source"
        with self.assertRaises(ArtifactError):
            self.gateway.prepare(self.identity, "foreign", self.tool, arguments, based_input_seq=0,
                context_revision=0, source_ref=reference)
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.gateway._closed)
        self.prepare()
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)

    async def test_preflight_slot_is_released_only_after_original_stop_and_retirement(self):
        self.prepare()
        key = (self.identity, self.catalog.bindings[0].tool)
        self.assertIn(key, self.observations._observers)
        self.assertIsNone(self.observations._observers[key])
        self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0))
        self.assertIn(key, self.observations._observers)
        self.gateway.signal_stop(self.identity)
        self.assertTrue(await self.gateway.drain_run(self.identity, timeout=0))
        self.assertNotIn(key, self.observations._observers)

    async def test_before_hook_veto_retains_original_audit_and_never_observes(self):
        evidence = asdict(self.source.reference)
        class Veto:
            async def before_call(self, view):
                return {"kind": "veto", "reason_code": "TEST_REFUSAL", "evidence_ref": evidence}
            async def after_call(self, view, result):
                raise AssertionError("No after hook for refused dispatch")
        self.gateway = self.make_gateway((("veto", Veto()),))
        with patch.object(DirectorySearchTools, "list_directory", side_effect=AssertionError("No vetoed call")):
            result = await self.gateway.execute(self.prepare())
        self.assertEqual(result.status, "denied")
        self.assertEqual(result.result["kind"], "not_started")
        self.assertEqual(result.result["reason_code"], "TEST_REFUSAL")
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT outcome FROM tool_hook_audit").fetchone()[0], "veto")
            self.assertIsNone(reader.execute("SELECT reservation_id FROM tool_calls").fetchone()[0])


if __name__ == "__main__":
    unittest.main()
