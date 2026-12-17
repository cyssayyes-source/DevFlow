"""Process validation argument construction stays deterministic."""

from types import SimpleNamespace
import unittest

from devflow.application.common.errors import AdmissionDenied
from devflow.application.tool_execution.validation import select_validation_request, selector_arguments


class ToolValidationTests(unittest.TestCase):
    @staticmethod
    def scope():
        return SimpleNamespace(executable="python", start_directory="tests",
            top_level_directory=".", pattern="test_*.py", timeout_seconds=12.5, max_output_bytes=4096)

    def test_selector_arguments_keep_scope_and_limits(self):
        scope = self.scope()
        self.assertEqual(selector_arguments(scope), {
            "command": {"mode": "direct", "executable": "python",
                "argv": ["-m", "unittest", "discover", "-s", "tests", "-t", ".", "-p", "test_*.py"]},
            "cwd": ".", "timeout_seconds": 12.5, "max_output_bytes": 4096,
        })

    def test_select_validation_request_requires_an_exact_selector(self):
        scope = self.scope()
        request = object()
        self.assertIs(select_validation_request((scope,), (request,), selector_arguments(scope)), request)
        self.assertIsNone(select_validation_request((scope,), (request,), {"command": {}}))

    def test_select_validation_request_rejects_ambiguous_frozen_scopes(self):
        scope = self.scope()
        with self.assertRaises(AdmissionDenied) as raised:
            select_validation_request((scope, scope), (object(), object()), selector_arguments(scope))
        self.assertEqual(raised.exception.code, "VALIDATION_SELECTOR_AMBIGUOUS")
