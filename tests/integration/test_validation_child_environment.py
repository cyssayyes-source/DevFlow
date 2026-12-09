"""Real selected-interpreter probes retain original Job cleanup and strict output."""

from copy import deepcopy
from dataclasses import asdict, replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.runtime.ports.validation_facts import EnvironmentSelection, ValidationFactsError, ValidationLimits
from devflow.runtime.validation_child_environment import bound_environment, capture_child_environment, expected_environment
from devflow.tools.validation_documents import canonical_document
from devflow.tools.validation_evidence import new_report_request
from tests.integration.test_process_validation import ValidationProcessFixture


@unittest.skipUnless(os.name == "nt", "Real Windows Job and selected interpreter required")
class ChildEnvironmentProbeTests(ValidationProcessFixture, unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "workspace"
        self.root.mkdir()
        (self.root / "reports").mkdir()
        (self.root / "test_never_import.py").write_text(
            "from pathlib import Path\nPath('test-imported').touch()\nraise AssertionError('Not a test run')\n",
            encoding="utf-8")
        self.executable = self.private_interpreter(Path(temporary.name) / "runtime", clean=True)
        self.environment = EnvironmentSelection()
        self.limits = ValidationLimits()
        self.report = new_report_request(call_id="probe_test", report_directory="reports", start_directory=".",
            top_level_directory=".", environment=self.environment)

    def capture(self, *, checkpoint=lambda: None, timeout=30):
        return capture_child_environment(run_id="run_probe", workspace_id="workspace_probe", run_epoch=1,
            execution_policy_digest="a" * 64, executable=str(self.executable), root=str(self.root),
            report=self.report, limits=self.limits, checkpoint=checkpoint, timeout=timeout)

    def facts(self, binding):
        return bound_environment(binding, executable=str(self.executable), root=str(self.root),
            selection=self.environment, limits=self.limits)

    def test_probe_has_real_identity_but_never_imports_tests_or_writes_report(self):
        binding = self.capture()
        facts = self.facts(binding)
        self.assertEqual(facts.uncertainty_reasons, ())
        self.assertEqual(facts.process.pid, binding["observation"]["identity"]["pid"])
        self.assertTrue(binding["observation"]["tree_stopped"])
        self.assertTrue(binding["observation"]["writers_drained"])
        self.assertFalse((self.root / "test-imported").exists())
        self.assertEqual(list((self.root / "reports").iterdir()), [])

    def test_stored_probe_rejects_forged_or_incomplete_identity_and_argv(self):
        binding = self.capture()
        edits = [
            lambda value: value.update(profile="other"),
            lambda value: value.update(nonce="f" * 64),
            lambda value: value.update(argv=[None] * 5),
            lambda value: value.update(argv=[]),
            lambda value: value.update(runner_sha256="invalid"),
            lambda value: value.update(runner_path="relative.py"),
            lambda value: value["observation"].update(tree_stopped=False),
            lambda value: value["observation"].update(writers_drained=False),
            lambda value: value["observation"].update(exit_code=1),
            lambda value: value["observation"]["identity"].update(pid=1),
            lambda value: value["observation"]["identity"].update(creation_time_100ns="1"),
            lambda value: value.pop("environment"),
        ]
        for edit in edits:
            changed = deepcopy(binding)
            edit(changed)
            with self.subTest(edit=edit), self.assertRaisesRegex(ValidationFactsError, "BINDING_INVALID"):
                self.facts(changed)

    def test_expected_binding_requires_original_request_nonce_selection_and_run(self):
        binding = self.capture()
        request = {"options": {"child_environment_binding": "selected-interpreter.v1",
            "request": {"executable": str(self.executable), "environment": asdict(self.environment),
                        "limits": asdict(self.limits)},
            "identity": {"run_id": "run_probe", "execution_epoch": 1}, "workspace_id": "workspace_probe"},
            "report": asdict(self.report), "environment_binding": binding}
        self.assertEqual(expected_environment(request, str(self.root)), self.facts(binding))
        edits = [
            lambda value: value["options"].update(child_environment_binding=None),
            lambda value: value["options"].pop("child_environment_binding"),
            lambda value: value.pop("environment_binding"),
            lambda value: value["options"]["identity"].update(run_id="foreign"),
            lambda value: value["options"]["identity"].update(execution_epoch=2),
            lambda value: value["options"].update(workspace_id="foreign"),
            lambda value: value["report"].update(nonce="f" * 64),
            lambda value: value["report"].update(pattern="test_other.py"),
        ]
        for edit in edits:
            changed = deepcopy(request)
            edit(changed)
            with self.subTest(edit=edit), self.assertRaises(ValidationFactsError):
                expected_environment(changed, str(self.root))
        legacy = deepcopy(request)
        legacy.pop("environment_binding")
        legacy["options"].pop("child_environment_binding")
        self.assertIsNone(expected_environment(legacy, str(self.root)))
        legacy["options"]["child_environment_binding"] = None
        with self.assertRaises(ValidationFactsError):
            expected_environment(legacy, str(self.root))

    def test_missing_malformed_truncated_or_foreign_probe_output_is_refused(self):
        collect = WindowsExecutionBackend.collect
        mutations = [
            lambda output: replace(output, stdout=b""),
            lambda output: replace(output, stdout=b"{}"),
            lambda output: replace(output, stdout=b"not json"),
            lambda output: replace(output, stdout=output.stdout + b"\n"),
            lambda output: replace(output, truncated=True),
            lambda output: replace(output, stderr=b"unverified startup output"),
            lambda output: replace(output, observation=replace(output.observation, exit_code=2)),
        ]
        for mutation in mutations:
            def altered(backend, identity):
                return mutation(collect(backend, identity))

            with self.subTest(mutation=mutation), patch.object(WindowsExecutionBackend, "collect", altered), \
                    self.assertRaises(ValidationFactsError):
                self.capture()
        for key, value in (("nonce", "f" * 64), ("runner_sha256", "f" * 64), ("argv", [])):
            def foreign(backend, identity):
                output = collect(backend, identity)
                body = loads(output.stdout)
                body[key] = value
                return replace(output, stdout=canonical_document(body).content)

            with self.subTest(key=key), patch.object(WindowsExecutionBackend, "collect", foreign), \
                    self.assertRaisesRegex(ValidationFactsError, "PROBE_MISMATCH"):
                self.capture()

    def track_starts(self, starts):
        start = WindowsExecutionBackend.start

        def tracked(backend, spec, reservation):
            identity = start(backend, spec, reservation)
            starts.append((backend, identity))
            return identity

        return patch.object(WindowsExecutionBackend, "start", tracked)

    def assert_closed(self, starts):
        self.assertEqual(len(starts), 1)
        backend, _identity = starts[0]
        self.assertTrue(backend._closed)
        self.assertEqual(backend._processes, {})
        self.assertEqual(backend._workspaces, {})

    def test_cancel_checkpoint_joins_and_disposes_original_job(self):
        starts = []

        def cancelled():
            if starts:
                raise ValidationFactsError("PROBE_CANCELLED")

        with self.track_starts(starts), self.assertRaisesRegex(ValidationFactsError, "PROBE_CANCELLED"):
            self.capture(checkpoint=cancelled)
        self.assert_closed(starts)
        self.assertFalse((self.root / "test-imported").exists())

    def test_timeout_closes_blocked_startup_and_original_job(self):
        site = self.executable.parent.parent / "Lib/site-packages"
        (site / "slow_startup.pth").write_text("import time; time.sleep(60)\n", encoding="utf-8")
        starts = []
        with self.track_starts(starts), self.assertRaises(ValidationFactsError):
            self.capture(timeout=0.3)
        self.assert_closed(starts)
        self.assertFalse((self.root / "test-imported").exists())

    def test_selected_dependency_byte_drift_is_not_hidden_by_unchanged_version(self):
        self.environment = EnvironmentSelection(distributions=("attrs",))
        self.report = replace(self.report, environment=self.environment)
        before = self.facts(self.capture())
        self.assertEqual(before.uncertainty_reasons, ())
        site = self.executable.parent.parent / "Lib/site-packages"
        (site / "attrs/py.typed").write_bytes(b"changed dependency bytes\n")
        after = self.facts(self.capture())
        self.assertIn("DISTRIBUTION_RECORD_MISMATCH", after.uncertainty_reasons)
        self.assertNotEqual(after.fingerprint, before.fingerprint)
