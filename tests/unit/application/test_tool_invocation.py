"""Reserved invocation application contract tests."""

import unittest
from types import SimpleNamespace

from devflow.application.tool_execution.invocation import build_reserved_invocation, reservation_document


class ToolInvocationTests(unittest.TestCase):
    def setUp(self):
        self.request = {
            "call_id": "call",
            "identity": {"run_id": "run", "execution_epoch": 2},
            "tool": {"tool_id": "native.read_file", "version": 1, "definition_digest": "b" * 64,
                      "definition_ref": {"artifact_id": "definition", "sha256": "a" * 64,
                                         "size_bytes": 1, "classification": "restricted_raw"}},
        }
        self.config = {"workspace_id": "workspace", "execution_policy_digest": "c" * 64}
        self.definition = {"limits": {
            "timeout_ms": 1000, "max_argument_bytes": 1000, "max_result_bytes": 1000,
            "max_artifact_bytes": 1000, "max_items": 10,
        }}
        def artifact(identifier, classification="restricted_raw"):
            return SimpleNamespace(reference=SimpleNamespace(
                artifact_id=identifier, sha256="a" * 64, size_bytes=1, classification=classification,
            ))
        self.arguments, self.workspace, self.reservation = artifact("arguments"), artifact("workspace"), artifact("reservation")

    def test_invocation_binds_all_evidence_references(self):
        invocation = build_reserved_invocation(
            self.request, self.config, self.definition,
            self.arguments, self.workspace, self.reservation, "2026-01-01T00:00:00Z",
        )
        self.assertEqual(invocation["call_id"], "call")
        self.assertEqual(invocation["arguments_ref"]["artifact_id"], "arguments")
        self.assertEqual(invocation["execution_workspace_ref"]["artifact_id"], "workspace")
        self.assertEqual(invocation["reservation_ref"]["artifact_id"], "reservation")
        self.assertEqual(invocation["deadline_at"], "2026-01-01T00:00:00Z")

    def test_reservation_document_contains_no_arguments(self):
        document = reservation_document(self.request, "reservation")
        self.assertEqual(document["reservation_id"], "reservation")
        self.assertNotIn("arguments", document)
