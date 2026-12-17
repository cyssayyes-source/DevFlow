"""Process validation argument construction stays deterministic."""

from types import SimpleNamespace
import unittest

from devflow.application.tool_execution.validation import selector_arguments


class ToolValidationTests(unittest.TestCase):
    def test_selector_arguments_keep_scope_and_limits(self):
        scope = SimpleNamespace(executable="python", start_directory="tests",
            top_level_directory=".", pattern="test_*.py", timeout_seconds=12.5, max_output_bytes=4096)
        self.assertEqual(selector_arguments(scope), {
            "command": {"mode": "direct", "executable": "python",
                "argv": ["-m", "unittest", "discover", "-s", "tests", "-t", ".", "-p", "test_*.py"]},
            "cwd": ".", "timeout_seconds": 12.5, "max_output_bytes": 4096,
        })
