import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest

from devflow.infrastructure.execution.windows import WindowsExecutionBackend, execution_spec_digest
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.application.tool_execution.ports import ExecutionReservation, ExecutionSpec
from devflow.tools.validation_facts import EnvironmentSelection, ManifestSelection, ValidationFactsError, ValidationLimits
from devflow.runtime.validation_child_environment import bound_environment, capture_child_environment
from devflow.tools.executor import ExecutionControl
from devflow.tools.input_manifest import ManifestCollector
from devflow.tools.process import ForegroundProcessTool
from devflow.tools.validation_documents import canonical_document, read_document
from devflow.tools.validation_environment import PythonEnvironmentCollector, environment_from_document
from devflow.tools.validation_evidence import ValidationEvidenceCollector, new_report_request, report_argv


@unittest.skipUnless(os.name == "nt", "Real Windows validation evidence and owned test process")
class ValidationEvidenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        directory = Path(self.temporary.name)
        self.root = directory / "workspace"
        self.root.mkdir()
        (self.root / "reports").mkdir()
        (self.root / "test_sample.py").write_text(
            "import unittest\nclass Sample(unittest.TestCase):\n def test_ok(self): self.assertEqual(2+2,4)\n", encoding="utf-8")
        # A private test interpreter uses the real executable, not the venv
        # redirector. No shared installation or distribution is rebuilt.
        source = Path(sys._base_executable).resolve()
        runtime = directory / "runtime"
        scripts = runtime / "Scripts"
        scripts.mkdir(parents=True)
        self.executable = scripts / "python.exe"
        shutil.copy2(source, self.executable)
        for dll in source.parent.glob("*.dll"):
            shutil.copy2(dll, scripts / dll.name)
        (runtime / "pyvenv.cfg").write_text(
            f"home = {source.parent}\ninclude-system-site-packages = false\nversion = {sys.version_info.major}.{sys.version_info.minor}\n",
            encoding="utf-8")
        site = runtime / "Lib" / "site-packages"
        site.mkdir(parents=True)
        repository = Path(__file__).resolve().parents[2]
        (site / "trusted_test_paths.pth").write_text(
            "\n".join((str(repository / "backend" / "src"), str(repository),
                       str(Path(sys.prefix) / "Lib" / "site-packages"))) + "\n", encoding="utf-8")
        self.committed = {}
        self.backend = WindowsExecutionBackend(verify_reservation=lambda value: self.committed.get(value.reservation_id) == value)
        self.addCleanup(self.backend.close)
        self.execution_workspace = self.backend.prepare(run_id="run_validation", workspace_id="workspace_validation",
                                                       run_epoch=1, root=str(self.root), execution_policy_digest="a" * 64)
        self.limits = ValidationLimits(max_file_bytes=8 * 1024 * 1024, max_document_bytes=4 * 1024 * 1024)
        self.workspace = WindowsWorkspace(self.root, max_file_bytes=self.limits.max_file_bytes)
        self.selection = ManifestSelection("unit-tests", (".",), excluded_roots=("reports",))
        self.manifests = ManifestCollector(self.workspace, selection=self.selection, access_guard=lambda *_: True,
                                           checkpoint=lambda: None, limits=self.limits)
        self.environments = PythonEnvironmentCollector(selection=EnvironmentSelection(), limits=self.limits)
        self.collector = ValidationEvidenceCollector(self.workspace, access_guard=lambda *_: True,
                                                     checkpoint=lambda: None, limits=self.limits)

    def prepare(self):
        request = new_report_request(call_id="validation_call", report_directory="reports", start_directory=".",
                                     top_level_directory=".", environment=EnvironmentSelection())
        spec = ExecutionSpec("run_validation", "workspace_validation", 1, "validation_call", "reservation_validation",
                             self.execution_workspace.execution_workspace_ref, "a" * 64,
                             report_argv(str(self.executable), str(self.root), request, limits=self.limits),
                             timeout_seconds=20, max_output_bytes=1024 * 1024)
        reservation = ExecutionReservation(spec.run_id, spec.workspace_id, spec.run_epoch, spec.call_id,
                                            spec.reservation_id, spec.execution_policy_digest, execution_spec_digest(spec))
        self.committed[reservation.reservation_id] = reservation
        return request, spec, reservation

    def begin(self, request, spec, reservation):
        return self.collector.begin(workspace=self.execution_workspace, capabilities=self.backend.capabilities(),
                                    spec=spec, reservation=reservation, request=request,
                                    pre_manifest=self.manifests.capture(), pre_environment=self.environments.capture_current())

    async def execute(self, spec, reservation):
        result = await ForegroundProcessTool(self.backend).execute(
            spec, reservation, ExecutionControl(time.monotonic() + 30, lambda: False))
        self.assertIsNotNone(result.observation, result.stderr.decode(errors="replace"))
        self.assertEqual(result.observation.state, "stopped", result.stderr.decode(errors="replace"))
        return result

    def finish(self, capture, facts):
        return self.collector.finish(capture, identity=facts.observation.identity, facts=facts,
                                     post_manifest=self.manifests.capture(), post_environment=self.environments.capture_current())

    def bound_begin(self, request, spec, reservation, *, parent=None):
        binding = capture_child_environment(run_id=spec.run_id, workspace_id=spec.workspace_id,
            run_epoch=spec.run_epoch, execution_policy_digest=spec.execution_policy_digest,
            executable=str(self.executable), root=str(self.root), report=request, limits=self.limits,
            checkpoint=lambda: None)
        expected = bound_environment(binding, executable=str(self.executable), root=str(self.root),
            selection=request.environment, limits=self.limits)
        return self.collector.begin(workspace=self.execution_workspace, capabilities=self.backend.capabilities(),
            spec=spec, reservation=reservation, request=request, expected_environment=expected,
            pre_manifest=self.manifests.capture(), pre_environment=parent or self.environments.capture_current())

    async def test_bound_child_retains_detected_parent_change_after_restore(self):
        request, spec, reservation = self.prepare()
        capture = self.bound_begin(request, spec, reservation)
        original = sys.path[:]
        try:
            sys.path.append(str(self.root / "transient-import-path"))
            self.environments.capture_current()
        finally:
            sys.path[:] = original
        facts = await self.execute(spec, reservation)
        post = self.environments.capture_current()
        self.assertEqual(post.fingerprint, capture.pre_environment.fingerprint)
        result = self.collector.finish(capture, identity=facts.observation.identity, facts=facts,
            post_manifest=self.manifests.capture(), post_environment=post)
        self.assertIsNotNone(result.report)
        self.assertIn("ENVIRONMENT_CHANGED", result.uncertainty_reasons)

    async def test_bound_child_still_requires_verified_parent_host_identity(self):
        request, spec, reservation = self.prepare()
        parent = read_document(self.environments.capture_current().document)
        parent["process"] = None
        parent["uncertainty_reasons"] = sorted(set(parent["uncertainty_reasons"]) | {"PROCESS_IDENTITY_UNVERIFIED"})
        capture = self.bound_begin(request, spec, reservation,
            parent=environment_from_document(canonical_document(parent), limits=self.limits))
        result = self.finish(capture, await self.execute(spec, reservation))
        self.assertIsNotNone(result.report)
        self.assertIn("PROCESS_IDENTITY_UNVERIFIED", result.uncertainty_reasons)
        self.assertIn("PARENT_HOST_SCOPE_UNVERIFIED", result.uncertainty_reasons)

    async def test_actual_authorized_job_report_retains_facts_without_passed(self):
        request, spec, reservation = self.prepare()
        capture = self.begin(request, spec, reservation)
        facts = await self.execute(spec, reservation)
        self.assertEqual(facts.observation.exit_code, 0, facts.stderr.decode(errors="replace"))
        for wrong in (replace(facts.observation.identity, run_id="foreign"),
                      replace(facts.observation.identity, creation_time_100ns=facts.observation.identity.creation_time_100ns + 1)):
            with self.subTest(identity=wrong), self.assertRaises(ValueError):
                self.collector.finish(capture, identity=wrong, facts=facts,
                                      post_manifest=self.manifests.capture(), post_environment=self.environments.capture_current())
        result = self.finish(capture, facts)
        self.assertIsNotNone(result.report, result.uncertainty_reasons)
        self.assertEqual(result.report.tests, 1)
        self.assertEqual(result.report.argv, spec.argv)
        self.assertEqual(result.report.before_environment.process.pid, facts.observation.identity.pid)
        self.assertEqual(result.report_document.content, (self.root / request.path).read_bytes())
        self.assertEqual(result.pre_manifest.input_fingerprint, result.post_manifest.input_fingerprint)
        self.assertIn("CHILD_ENVIRONMENT_DIFFERS_FROM_PARENT", result.uncertainty_reasons)
        self.assertFalse(hasattr(result, "passed"))
        body = read_document(result.document)
        self.assertEqual(body["reservation"]["spec_digest"], reservation.spec_digest)
        self.assertEqual(body["process"]["observation"]["identity"]["creation_time_100ns"], facts.observation.identity.creation_time_100ns)
        self.assertTrue(body["report_verified"])

    async def test_explicit_interference_and_sampled_restore_remain_uncertain(self):
        request, spec, reservation = self.prepare()
        capture = self.begin(request, spec, reservation)
        target = self.root / "test_sample.py"
        original = target.read_bytes()
        target.write_bytes(original + b"# temporary\n")
        self.collector.observe_manifest(capture, self.manifests.capture())
        target.write_bytes(original)
        self.collector.record_interference(capture, reason="EXTERNAL_WRITE", paths=("test_sample.py",))
        facts = await self.execute(spec, reservation)
        result = self.finish(capture, facts)
        self.assertEqual(result.pre_manifest.input_fingerprint, result.post_manifest.input_fingerprint)
        self.assertIn("test_sample.py", result.observed_changes)
        self.assertIn("OBSERVED_INTERFERENCE:EXTERNAL_WRITE", result.uncertainty_reasons)
        self.assertIn("INPUT_CHANGED_DURING_WINDOW", result.uncertainty_reasons)

    async def test_foreign_nonce_rejected_and_original_raw_report_retained(self):
        request, spec, reservation = self.prepare()
        capture = self.begin(request, spec, reservation)
        facts = await self.execute(spec, reservation)
        path = self.root / request.path
        frames = [json.loads(line) for line in path.read_bytes().splitlines()]
        for frame in frames:
            frame["nonce"] = "f" * 64
        path.write_bytes(b"".join(canonical_document(frame).content + b"\n" for frame in frames))
        result = self.finish(capture, facts)
        self.assertIsNone(result.report)
        self.assertIn("REPORT_INVOCATION_MISMATCH", result.uncertainty_reasons)
        self.assertEqual(result.report_document.content, path.read_bytes())

    async def test_unknown_stop_does_not_read_or_promote_success_report(self):
        request, spec, reservation = self.prepare()
        capture = self.begin(request, spec, reservation)
        facts = await self.execute(spec, reservation)
        unknown = replace(facts, outcome="unknown", observation=replace(facts.observation, state="unknown"))
        result = self.finish(capture, unknown)
        self.assertIsNone(result.report)
        self.assertIsNone(result.report_document)
        self.assertIn("PROCESS_STOP_UNVERIFIED", result.uncertainty_reasons)
        self.assertIn("REPORT_NOT_READ_WHILE_WRITERS_UNVERIFIED", result.uncertainty_reasons)

    async def test_zero_exit_with_empty_report_is_not_test_evidence(self):
        request, spec, reservation = self.prepare()
        capture = self.begin(request, spec, reservation)
        facts = await self.execute(spec, reservation)
        (self.root / request.path).write_bytes(b"success\n")
        result = self.finish(capture, facts)
        self.assertIsNone(result.report)
        self.assertEqual(result.report_document.content, b"success\n")
        self.assertTrue(result.uncertainty_reasons)

    async def test_failed_test_preserves_counts_and_original_exit(self):
        (self.root / "test_sample.py").write_text(
            "import unittest\nclass Sample(unittest.TestCase):\n def test_bad(self): self.fail()\n", encoding="utf-8")
        request, spec, reservation = self.prepare()
        capture = self.begin(request, spec, reservation)
        facts = await self.execute(spec, reservation)
        result = self.finish(capture, facts)
        self.assertIsNotNone(result.report, result.uncertainty_reasons)
        self.assertEqual(result.report.failures, 1)
        self.assertEqual(facts.observation.exit_code, 1)

    async def test_cancelled_actual_test_retains_unfinished_report_and_stop_facts(self):
        (self.root / "test_sample.py").write_text(
            "import time,unittest\nfrom pathlib import Path\nclass Sample(unittest.TestCase):\n"
            " def test_wait(self):\n  Path('reports/started').write_bytes(b'1')\n  time.sleep(60)\n", encoding="utf-8")
        request, spec, reservation = self.prepare()
        capture = self.begin(request, spec, reservation)
        task = asyncio.create_task(self.execute(spec, reservation))
        try:
            async with asyncio.timeout(15):
                while not (self.root / "reports" / "started").exists():
                    if task.done():
                        self.fail(f"Test exited before its readiness barrier: {await task}")
                    await asyncio.sleep(0.02)
            task.cancel()
            facts = await task
        finally:
            if not task.done():
                task.cancel()
                await task
        self.assertEqual(facts.outcome, "cancelled")
        result = self.finish(capture, facts)
        self.assertIsNone(result.report)
        self.assertEqual(len(result.report_document.content.splitlines()), 1)
        self.assertIn("PROCESS_INTERRUPTED_OR_FAILED", result.uncertainty_reasons)
        self.assertTrue(facts.observation.tree_stopped and facts.observation.writers_drained)

    async def test_existing_report_and_changed_reservation_refuse_before_execution(self):
        request, spec, reservation = self.prepare()
        (self.root / request.path).write_bytes(b"old-report")
        with self.assertRaisesRegex(ValidationFactsError, "REPORT_ALREADY_EXISTS"):
            self.begin(request, spec, reservation)
        with self.assertRaises(ValueError):
            self.begin(request, replace(spec, call_id="other"), reservation)
        self.assertEqual((self.root / request.path).read_bytes(), b"old-report")
        self.assertFalse(self.backend._processes)

    async def test_capture_cannot_be_forged_with_equal_reconstructed_fields(self):
        request, spec, reservation = self.prepare()
        capture = self.begin(request, spec, reservation)
        with self.assertRaisesRegex(ValidationFactsError, "CAPTURE_NOT_CURRENT"):
            self.collector.observe_manifest(replace(capture), capture.pre_manifest)


if __name__ == "__main__":
    unittest.main()
