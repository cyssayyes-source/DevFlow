"""Frozen selectors over offline SDK adoption, the original verifier and approval.

The role/checkpoint harness is explicit test composition. Actual Windows process
evidence is collected without claiming machine-passed or normal desktop startup.
"""

import asyncio
import os
import sys
import threading
from contextlib import AsyncExitStack
from datetime import datetime, timezone
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
import tempfile
import shutil
import unittest
from unittest.mock import patch

import httpx

from devflow.agent.decisions import DecisionBasis, DecisionSource
from devflow.context.ports import SourceGuard
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.role_candidates import ToolCallMapping
from devflow.runtime.scheduler import RunScheduler
from devflow.application.tool_execution.validation_calls import ValidationToolCalls, selector_arguments
from devflow.runtime.validation_tool_calls import (
    WorkspaceValidationPolicyAdapter,
    verify_validation_mapping as verify_legacy_validation_mapping,
)
from devflow.runtime.validation_child_environment import expected_environment
from devflow.runtime.validation_applicability import ValidationApplicabilityService
from devflow.application.tool_execution.ports import ExecutionError
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.runtime.workspace_validation import UnittestScope, WorkspaceValidationPolicies
from devflow.tools.validation_facts import EnvironmentSelection, ManifestSelection
from devflow.tools.validation import canonical_bytes
from tests.integration.test_process_validation import ValidationProcessFixture
from tests.models.generic_fixtures import tool_response
from tests.runtime import test_role_candidates as role_tests
from devflow.context.meter import ByteEstimatePolicy
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.context.ports import CapacityPolicy
from devflow.application.common.credentials import ProviderBinding
from devflow.application.models.ports import ModelBinding
from devflow.runtime.sources_v2 import GenericContextSourceService
from devflow.runtime.tool_cycle import ToolCallVerifier
from devflow.runtime.tools import ReadOnlyToolGateway


@unittest.skipUnless(os.name == "nt", "Real Windows Job and consumed human approval required")
class FrozenValidationCallTests(ValidationProcessFixture, unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        repository = Path(__file__).resolve().parents[2]
        cls._runtime_temporary = tempfile.TemporaryDirectory(dir=repository)
        cls.addClassCleanup(cls._runtime_temporary.cleanup)
        fixture = cls("runTest")
        cls._runtime_executable = fixture.private_interpreter(
            Path(cls._runtime_temporary.name) / "runtime", clean=True)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def setUp(self):
        from devflow.application.workspaces.registration import WorkspaceRegistrationService
        original_create = WorkspaceRegistrationService.create

        def register_workspace(service, *, name, root):
            Path(root, "reports").mkdir()
            Path(root, "test_sample.py").write_text(
                "import unittest\nclass Sample(unittest.TestCase):\n"
                " def test_sample(self): self.assertEqual(2 + 2, 4)\n", encoding="utf-8")
            return original_create(service, name=name, root=root)

        schedule = RunScheduler.schedule
        def freeze_before_schedule(scheduler, run_id):
            policies = WorkspaceValidationPolicies(scheduler, self.store)
            with scheduler.database.snapshot() as db:
                workspace_id = db.execute("SELECT workspace_id FROM runs WHERE id=?", (run_id,)).fetchone()[0]
            # The runtime contains immutable copied dependencies. Tests share it
            # serially and remove their deliberately injected environment changes
            # during cleanup, avoiding a full dependency copy for every case.
            self.addCleanup(self._clean_shared_runtime_mutations)
            executable = self._runtime_executable
            self.scope = UnittestScope(
                executable=str(executable),
                selection=ManifestSelection("unit-tests", (".",), excluded_roots=("reports",)),
                environment=EnvironmentSelection(), report_directory="reports", pattern="test_sample.py")
            policies.configure(workspace_id, (self.scope,), expected_version=None,
                               idempotency_key="frozen_validation_policy")
            self.policies = policies
            self.frozen = policies.freeze_run(run_id)
            return schedule(scheduler, run_id)

        with patch.object(WorkspaceRegistrationService, "create", register_workspace), \
             patch.object(RunScheduler, "schedule", freeze_before_schedule):
            self.setup_process()
        self.validation_calls = ValidationToolCalls(WorkspaceValidationPolicyAdapter(self.policies), self.gateway)
        self.mapping = self._mapping()

    def _clean_shared_runtime_mutations(self):
        site = Path(self._runtime_executable).parent.parent / "Lib" / "site-packages"
        for name in ("changed.pth", "slow_startup.pth"):
            (site / name).unlink(missing_ok=True)
        shutil.rmtree(site / "unverified.egg-info", ignore_errors=True)
        shutil.rmtree(Path(self._runtime_executable).parent.parent / "additional-imports",
                      ignore_errors=True)

    def _mapping(self):
        basis = DecisionBasis(
            self.run["id"], self.identity.execution_epoch, 0, 0,
            SourceGuard("validation-test", "a" * 64, "b" * 64, "c" * 64, ()),
            "d" * 64)
        source = DecisionSource(basis, "model-step", "attempt", self.source.reference.artifact_id)
        invocation = {"tool": self.tool, "arguments": selector_arguments(self.scope)}
        document = canonical_bytes({"invocation": invocation})
        return ToolCallMapping("frozen_validation_call", "frozen_validation_group", source, 0,
            "provider_validation_call", "execute_process", document, canonical_bytes({}))

    async def adopt_original_mapping(self):
        f = role_tests.OpenAIRoleCandidateTests("test_native_mapping_is_exact_durable_and_never_executes_tools")
        resources = AsyncExitStack()
        self.addAsyncCleanup(resources.aclose)
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, resources.enter_async_context
        f.db, f.store, f.run, f.identity = self.db, self.store, self.run, self.identity
        f.scheduler, f.runs = self.scheduler, self.runs
        model_store = self.data / "model"
        model_store.mkdir()
        f.root, f.native, f.service = model_store, self.catalog, self.runs
        f.now = datetime.now(timezone.utc)
        f.http_calls, f.secret_reads, f.http_transports = [], [], []
        f.streaming = False
        f.tool, f.arguments = self.tool, selector_arguments(self.scope)
        f.provider_name = "execute_process"

        async def response(request):
            f.http_calls.append(request)
            return httpx.Response(200, json=tool_response("openai", name=f.provider_name,
                arguments=f.arguments, call_id=f.provider_call_id))

        f.http_handler = response
        f.catalog = self.runs.configuration(self.run["id"])["catalog"]
        f.profile = {"provider_id": "openai", "model_id": "offline", "config_version": 1,
            "adapter_version": "native-source-sdk-v1", "capability_version": "native-read-v1",
            "api_profile": "openai.responses.v1"}
        f.binding = ProviderBinding(**self.runs.configuration(self.run["id"])["provider_binding"])
        f.context = {"run_id": self.run["id"], "workspace_id": self.run["workspace_id"],
                     "execution_epoch": self.identity.execution_epoch, "context_revision": 0, "based_input_seq": 0}
        f.sources = GenericContextSourceService(self.db, self.store, self.store, catalog=self.catalog.metadata)
        f.model = ModelBinding(f.binding.endpoint, f.binding.credential_ref, f.profile)
        f.capacity = CapacityPolicy(20000, 19000, 1000, 0)
        f.estimate_policy = ByteEstimatePolicy(sha256(canonical_bytes(f.profile)).hexdigest(),
                                              "native-source-sdk-v1", 1, 1024, 32, 64)
        f.resolver = PersistentCredentialResolver(SqliteProviderConfigurations(self.db), secret_reader=lambda _: "offline-secret")
        f.credentials = BoundModelCredentials(f.binding, f.model, f.resolver)
        f.artifacts = RunModelArtifacts(self.run["id"], reader=self.store, writer=self.store, register=f.register_artifact)
        outcome = await f.adopt()
        roles = f.role_service()
        decision = await roles.load_role_decision(self.identity, outcome)
        group = await roles.load_tool_group(self.identity, decision.group_ref)
        with self.db.transaction() as tx:
            self.mapping = roles.original_group(tx, self.identity, group)[0]
        verifier = ToolCallVerifier(roles, f.sources.source_check)
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.catalog.metadata, self.store,
            bindings=(), process=self.journal, call_check=verifier)
        self.validation_calls = ValidationToolCalls(WorkspaceValidationPolicyAdapter(self.policies), self.gateway)
        verifier.validation = self.validation_calls
        self.source = self.artifacts.get_artifact(group.group_ref)
        self.assertIsNotNone(self.source)
        self.assertEqual(len(f.http_calls), 1)
        await resources.aclose()

    async def test_selector_is_bound_to_original_process_approval_journal_and_replay(self):
        await self.adopt_original_mapping()
        prepared = await self.validation_calls.prepare_async(
            self.identity, self.mapping, asdict(self.source.reference))
        self.assertIsNotNone(prepared)
        doc = self.gateway._document(prepared)
        original = doc["validation_request"]["document"]
        expected = expected_environment(original, str(self.repo))
        self.assertIsNotNone(expected)
        self.assertEqual(expected.uncertainty_reasons, ())
        self.assertNotEqual(expected.executable, sys.executable)
        self.assertFalse((self.repo / original["report"]["path"]).exists())
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 0)
        with patch("devflow.runtime.validation_child_environment.capture_child_environment",
                   side_effect=AssertionError("Request replay must retain the approved baseline")):
            replay = self.validation_calls.prepare(self.identity, self.mapping, asdict(self.source.reference))
            replay_doc = self.gateway._document(replay)
            self.assertEqual(replay_doc["validation_request"]["document"], original)
            self.assertEqual(replay_doc["request"]["validation_request_hash"], doc["request"]["validation_request_hash"])
        with self.db.transaction() as tx:
            self.assertTrue(self.validation_calls.verify(tx, doc, self.mapping))
            verify_legacy_validation_mapping(
                tx,
                doc["request"],
                doc["validation_request"]["document"],
                self.mapping.call_id,
                self.mapping.invocation,
            )
        await self.approve(prepared)
        start = self.journal.backend.start
        starts = []

        def counted_start(spec, reservation):
            starts.append((spec, reservation))
            return start(spec, reservation)

        with patch.object(self.journal.backend, "start", counted_start):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(len(starts), 1)
        rows = self.validation_rows("validation_requests")
        records = self.validation_rows("validation_records")
        self.assertEqual((len(rows), len(records)), (1, 1))
        row, observed = self.validation_result()
        self.assertEqual(observed["physical"]["outcome"], "succeeded")
        self.assertTrue(observed["report_verified"])
        self.assertEqual(observed["counts"]["tests"], 1)
        self.assertEqual(observed["uncertainty_reasons"], [])
        self.assertEqual(observed["validation_status"], "inconclusive")
        with patch.object(self.journal.backend, "start", side_effect=AssertionError("approval replay must not rerun")):
            self.assertEqual(await self.gateway.execute(prepared), result)
            self.assertEqual(await self.gateway.retry_validation_settlement(self.identity, self.mapping.call_id), result)
        self.assertEqual(len(self.validation_rows("validation_records")), 1)
        self.assertEqual(len(starts), 1)
        assessment = self.policies.observe_completion(self.identity)
        self.assertEqual(assessment.status, "passed", assessment.assessment)
        with self.db.transaction() as tx:
            self.policies.recheck_completion(tx, assessment)
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM role_tool_mappings").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
        reader = ValidationApplicabilityService(self.scheduler, self.store)
        with patch("devflow.runtime.validation_applicability.capture_child_environment",
                   side_effect=ExecutionError("PROBE_UNAVAILABLE")):
            unavailable = reader.inspect(self.identity, row["id"], requirements_ref=self.source.reference)
        self.assertEqual(unavailable.current_status, "inconclusive")
        self.assertIn("VALIDATION_CURRENT_FACTS_UNAVAILABLE", unavailable.reasons)
        self.change_import_path()
        changed = reader.inspect(self.identity, row["id"], requirements_ref=self.source.reference)
        self.assertEqual(changed.current_status, "inconclusive")
        self.assertIn("VALIDATION_ENVIRONMENT_CHANGED", changed.reasons)
        self.assertEqual(self.validation_rows("validation_records"), [row])

    def change_import_path(self):
        runtime = Path(self.scope.executable).parent.parent
        extra = runtime / "additional-imports"
        extra.mkdir()
        (runtime / "Lib/site-packages/changed.pth").write_text(str(extra) + "\n", encoding="utf-8")

    async def test_changed_selected_environment_after_approval_stays_inconclusive(self):
        prepared = self.validation_calls.prepare(self.identity, self.mapping, asdict(self.source.reference))
        baseline = self.gateway._document(prepared)["validation_request"]["document"]
        await self.approve(prepared)
        self.change_import_path()
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        row, observed = self.validation_result()
        self.assertTrue(observed["report_verified"])
        self.assertIn("CHILD_ENVIRONMENT_DIFFERS_FROM_EXPECTED", observed["uncertainty_reasons"])
        self.assertNotIn("CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT", observed["uncertainty_reasons"])
        self.assertEqual(self.original_request(), baseline)
        assessment = self.policies.observe_completion(self.identity)
        self.assertEqual(assessment.status, "inconclusive")
        self.assertEqual(self.validation_rows("validation_records"), [row])

    async def test_selected_environment_with_editable_metadata_is_not_accepted(self):
        site = Path(self.scope.executable).parent.parent / "Lib/site-packages"
        (site / "unverified.egg-info").mkdir()
        prepared = self.validation_calls.prepare(self.identity, self.mapping, asdict(self.source.reference))
        await self.approve(prepared)
        result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        _, observed = self.validation_result()
        self.assertIn("DISTRIBUTION_EDITABLE", observed["uncertainty_reasons"])
        assessment = self.policies.observe_completion(self.identity)
        self.assertEqual(assessment.status, "inconclusive")

    async def test_bound_malformed_report_keeps_truthful_inconclusive_result(self):
        prepared = self.validation_calls.prepare(self.identity, self.mapping, asdict(self.source.reference))
        await self.approve(prepared)
        collect = self.validation.collect_after

        def malformed(doc, result):
            (self.repo / self.original_request()["report"]["path"]).write_bytes(b"success\n")
            return collect(doc, result)

        with patch.object(self.validation, "collect_after", malformed):
            await self.gateway.execute(prepared)
        row, observed = self.validation_result()
        self.assertFalse(observed["report_verified"])
        applicability = ValidationApplicabilityService(self.scheduler, self.store).inspect(
            self.identity, row["id"], requirements_ref=self.source.reference)
        self.assertEqual(applicability.current_status, "inconclusive")
        self.assertIn("VALIDATION_REPORT_UNVERIFIED", applicability.reasons)

    async def test_cancelled_preparation_stays_owned_until_probe_job_cleanup(self):
        await self.check_preparation_stop(cancel=True)

    async def test_local_stop_fences_preparation_and_drain_joins_probe_cleanup(self):
        await self.check_preparation_stop(cancel=False)

    async def check_preparation_stop(self, *, cancel):
        site = Path(self.scope.executable).parent.parent / "Lib/site-packages"
        (site / "slow_startup.pth").write_text("import time; time.sleep(60)\n", encoding="utf-8")
        started, closing, release = threading.Event(), threading.Event(), threading.Event()
        probes = []
        start, close = WindowsExecutionBackend.start, WindowsExecutionBackend.close

        def tracked(backend, spec, reservation):
            identity = start(backend, spec, reservation)
            probes.append(backend)
            started.set()
            return identity

        def held_close(backend):
            if backend in probes:
                closing.set()
                if not release.wait(10):
                    raise AssertionError("Probe cleanup was not released")
            return close(backend)

        with patch.object(WindowsExecutionBackend, "start", tracked), \
                patch.object(WindowsExecutionBackend, "close", held_close):
            task = asyncio.create_task(self.validation_calls.prepare_async(
                self.identity, self.mapping, asdict(self.source.reference)))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 10))
                if cancel:
                    task.cancel()
                self.gateway.signal_stop(self.identity)
                self.assertTrue(await asyncio.to_thread(closing.wait, 10))
                self.assertFalse(task.done())
                self.assertFalse(await self.gateway.drain_run(self.identity, timeout=0.02))
            finally:
                release.set()
                with self.assertRaises(asyncio.CancelledError if cancel else AdmissionDenied):
                    await task
        self.assertTrue(await self.gateway.drain_run(self.identity))
        self.assertEqual(len(probes), 1)
        self.assertTrue(probes[0]._closed)
        self.assertEqual(probes[0]._processes, {})
        self.assertEqual(self.validation_rows("validation_requests"), [])
        with self.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM process_authorizations").fetchone()[0], 0)
        self.assertEqual(list((self.repo / "reports").iterdir()), [])

    async def test_changed_selector_or_sealed_validation_document_is_refused(self):
        changed_scope = replace(self.scope, pattern="test_other.py")
        changed = replace(self.mapping, _document=canonical_bytes({"invocation": {
            "tool": self.tool, "arguments": selector_arguments(changed_scope)}}))
        self.assertIsNone(self.validation_calls.prepare(self.identity, changed, asdict(self.source.reference)))
        prepared = self.validation_calls.prepare(self.identity, self.mapping, asdict(self.source.reference))
        self.assertIsNotNone(prepared)
        doc = self.gateway._document(prepared)
        doc["request"]["validation_request_hash"] = "0" * 64
        with self.db.transaction() as tx, self.assertRaisesRegex(AdmissionDenied, "VALIDATION_SELECTOR_MISMATCH"):
            self.validation_calls.verify(tx, doc, self.mapping)
