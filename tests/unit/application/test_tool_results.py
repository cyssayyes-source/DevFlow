"""Native observation result application rules."""

import unittest

from contracts.validation import ContractError
from devflow.application.tool_execution.results import validate_native_observation, successful_observation_result
from devflow.tools.native_types import NativeObservation


class ToolResultTests(unittest.TestCase):
    def test_validation_checks_shape_budgets_and_output_schema(self):
        observation = NativeObservation({"entries": []}, {"bytes": 1}, False)
        calls = []
        validate_native_observation(
            "list_files", observation,
            output_validator=lambda value: calls.append(value),
            max_result_bytes=100,
            max_artifact_bytes=100,
        )
        self.assertEqual(calls, [{"entries": []}])

        with self.assertRaises(ContractError):
            validate_native_observation(
                "list_files", NativeObservation([], {}, False),
                output_validator=lambda value: None,
                max_result_bytes=100,
                max_artifact_bytes=100,
            )

    def test_success_result_only_contains_references(self):
        observation = NativeObservation({"entries": []}, {"bytes": 1}, True)
        result = successful_observation_result(
            "call", {"tool_id": "native.list_files", "version": 1, "definition_digest": "a" * 64,
                      "definition_ref": {"artifact_id": "definition", "sha256": "a" * 64,
                                         "size_bytes": 1, "classification": "restricted_raw"}},
            observation,
            {"artifact_id": "data", "sha256": "a" * 64, "size_bytes": 1, "classification": "restricted_raw"},
            {"artifact_id": "evidence", "sha256": "a" * 64, "size_bytes": 1, "classification": "restricted_raw"},
        )
        self.assertEqual(result["outcome"], "succeeded")
        self.assertTrue(result["truncated"])
