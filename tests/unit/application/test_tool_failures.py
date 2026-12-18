"""Failure envelope rules for native tool execution."""

import unittest

from devflow.application.tool_execution.failures import failure_result


class ToolFailureTests(unittest.TestCase):
    def test_failure_publishes_separate_data_and_evidence(self):
        records = []

        def put(content, kind):
            records.append((content, kind))
            return {
                "artifact_id": kind,
                "sha256": "a" * 64,
                "size_bytes": len(content),
                "classification": "restricted_raw",
            }

        result = failure_result(
            {"call_id": "call", "tool": {"tool_id": "read_file", "version": 1}},
            "failed",
            "FILE_NOT_FOUND",
            put=put,
        )
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual([kind for _, kind in records], ["tool_evidence", "tool_data"])
        self.assertEqual(result["evidence_ref"]["artifact_id"], "tool_evidence")
        self.assertEqual(result["data_ref"]["artifact_id"], "tool_data")
