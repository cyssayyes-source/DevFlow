"""Aggregation policy tests; synthetic observations are not machine evidence."""

from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.runs.graph import GraphIdentity
from devflow.tools.validation_facts import EnvironmentSelection, ManifestSelection, ValidationLimits
from devflow.runtime.validation_applicability import ValidationApplicability
from devflow.runtime.validation_records import ValidationRequest
from devflow.runtime.validation_requirements import (
    ValidationRequirementsService, ValidationScopeAssessment, _overall, _specification,
)


class ValidationRequirementsPolicyTests(unittest.TestCase):
    def setUp(self):
        self.reference = ArtifactRef("requirements", "a" * 64, 3, "restricted_raw")
        self.request = ValidationRequest(str(Path("python.exe").absolute()),
            ManifestSelection("unit", (".",), excluded_roots=("reports",)),
            EnvironmentSelection(), asdict(self.reference), "reports")
        self.identity = GraphIdentity("run", "thread", 1, "graph", 1)
        self.result = ArtifactRef("result", "b" * 64, 20, "restricted_raw")

    def scope(self, status):
        return ValidationScopeAssessment(status, "c" * 64, status, (), None, (), ())

    def test_aggregate_requires_every_scope_and_keeps_definite_failure_precedence(self):
        cases = (((), "inconclusive"), (("not_run",), "not_run"), (("not_run", "not_run"), "not_run"),
            (("passed", "passed"), "passed"), (("passed", "not_run"), "inconclusive"),
            (("passed", "inconclusive"), "inconclusive"), (("failed", "not_run"), "failed"),
            (("failed", "inconclusive"), "failed"))
        for statuses, expected in cases:
            with self.subTest(statuses=statuses):
                self.assertEqual(_overall(tuple(self.scope(status) for status in statuses)), expected)

    def test_required_selection_freezes_caller_dictionary_and_order(self):
        service = ValidationRequirementsService
        other = replace(self.request, selection=replace(self.request.selection, scope_id="other"))
        first = service._selection((self.request, other), self.reference)
        second = service._selection((other, self.request), self.reference)
        self.assertEqual(first, second)
        original = first["unit"]
        self.request.requirements_ref["sha256"] = "f" * 64
        self.assertEqual(first["unit"], original)
        with self.assertRaises(AdmissionDenied):
            service._selection((self.request,), self.reference)

    def test_empty_duplicate_and_excessive_requirements_refuse(self):
        for scopes in ((), (self.request, self.request), (self.request,) * 17, [self.request]):
            with self.subTest(count=len(scopes)), self.assertRaises(AdmissionDenied):
                ValidationRequirementsService._selection(scopes, self.reference)

    def test_every_execution_parameter_changes_coverage_except_explicit_rerun_id(self):
        original = _specification(asdict(self.request))
        for changes in ({"pattern": "other*.py"}, {"start_directory": "tests"},
                {"top_level_directory": "src"}, {"report_directory": "other"},
                {"executable": str(Path("other.exe").absolute())}, {"timeout_seconds": 60},
                {"max_output_bytes": 1024}, {"limits": ValidationLimits(max_cases=1)},
                {"environment": EnvironmentSelection(distributions=("example",))},
                {"selection": replace(self.request.selection, required_files=("test_other.py",))},
                {"requirements_ref": asdict(replace(self.reference, artifact_id="other"))}):
            with self.subTest(changes=changes):
                self.assertNotEqual(_specification(asdict(replace(self.request, **changes))), original)
        self.assertEqual(_specification(asdict(replace(self.request, supersedes_id="previous"))), original)

    def service(self, status="passed"):
        observation = ValidationApplicability("new", "new-call", "unit", self.result, status, status,
            (), "2026-12-07T00:00:00Z", "c" * 64, "d" * 64)
        reader = SimpleNamespace(scheduler=SimpleNamespace(), store=None, database=None,
                                inspect=Mock(return_value=observation))
        return ValidationRequirementsService(reader), reader

    def row(self, call_id, validation_id, supersedes_id=None):
        return {"call_id": call_id, "validation_id": validation_id, "supersedes_id": supersedes_id,
                "result_ref": self.result.artifact_id}

    def test_completed_explicit_rerun_selects_only_new_head(self):
        service, reader = self.service()
        spec = _specification(asdict(self.request))
        rows = [self.row("old-call", "old"), self.row("new-call", "new", "old")]
        observed = service._scope(self.identity, "unit", spec, self.reference, rows,
                                  {"old-call": b"old specification", "new-call": spec})
        self.assertEqual(observed.current_status, "passed")
        self.assertEqual(observed.validation_ids, ("old", "new"))
        self.assertEqual(observed.specification_digest, sha256(spec).hexdigest())
        reader.inspect.assert_called_once_with(self.identity, "new", requirements_ref=self.reference)

    def test_incomparable_heads_and_pending_supersession_never_select_an_old_pass(self):
        for rows, reason in (([self.row("old-call", "old"), self.row("new-call", "new")],
                              "VALIDATION_RERUN_AMBIGUOUS"),
                ([self.row("old-call", "old"), self.row("new-call", None, "old")],
                 "VALIDATION_RERUN_PENDING")):
            with self.subTest(reason=reason):
                service, reader = self.service()
                observed = service._scope(self.identity, "unit", b"spec", self.reference, rows, {})
                self.assertEqual(observed.current_status, "inconclusive")
                self.assertIn(reason, observed.reasons)
                self.assertIsNone(observed.observation)
                reader.inspect.assert_not_called()

    def test_matching_name_with_different_spec_cannot_satisfy_scope(self):
        service, _ = self.service()
        observed = service._scope(self.identity, "unit", b"required", self.reference,
            [self.row("new-call", "new")], {"new-call": b"different"})
        self.assertEqual(observed.current_status, "inconclusive")
        self.assertEqual(observed.observation.test_outcome, "passed")
        self.assertIn("VALIDATION_REQUIRED_SPECIFICATION_MISMATCH", observed.reasons)


if __name__ == "__main__":
    unittest.main()
