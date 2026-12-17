"""Frozen catalog references must remain bound to the same workspace and artifact."""

from dataclasses import replace
import unittest

from devflow.application.common.errors import AdmissionDenied
from devflow.application.skills.catalog import CatalogBinding, SKILL_CATALOG_KIND


class CatalogBindingTests(unittest.TestCase):
    binding = CatalogBinding("workspace", "artifact", "hash", SKILL_CATALOG_KIND, "hash")

    def test_only_matching_artifact_can_be_used(self):
        self.assertEqual(self.binding.verified_id("workspace"), "artifact")
        for change in (dict(artifact_hash="changed"), dict(artifact_kind="other"),
                       dict(artifact_hash=None, artifact_kind=None)):
            with self.subTest(change=change), self.assertRaisesRegex(AdmissionDenied, "SKILL_CATALOG_CORRUPT"):
                replace(self.binding, **change).verified_id("workspace")

    def test_workspace_mismatch_preserves_operation_errors(self):
        with self.assertRaisesRegex(AdmissionDenied, "CONTEXT_IDENTITY_CONFLICT"):
            self.binding.verified_id("other")
        with self.assertRaisesRegex(AdmissionDenied, "SKILL_CATALOG_UNAVAILABLE"):
            self.binding.verified_id("other", loading=True)
