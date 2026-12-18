"""Run tool capability admission rules."""

import unittest

from devflow.application.runs.tool_support import supports_run_tool
from devflow.application.common.serialization import canonical_json


class RunToolSupportTests(unittest.TestCase):
    def setUp(self):
        self.tool = {"tool_id": "native.apply_patch", "version": 1,
                     "definition_digest": "a" * 64,
                     "definition_ref": {"artifact_id": "definition", "sha256": "a" * 64,
                                        "size_bytes": 1, "classification": "restricted_raw"}}
        self.base = {
            "recovery_class": "verifiable_write",
            "origin": {"kind": "native"},
            "cancellation": "cooperative",
            "required_capabilities": ["workspace_write"],
        }

    def test_read_only_tools_are_always_supported(self):
        definition = {**self.base, "recovery_class": "read_only"}
        self.assertTrue(supports_run_tool(self.tool, definition, patch_tools=frozenset(), process_tools=frozenset()))

    def test_write_tools_require_exact_approved_binding(self):
        key = canonical_json(self.tool)
        self.assertTrue(supports_run_tool(self.tool, self.base, patch_tools=frozenset({key}), process_tools=frozenset()))
        self.assertFalse(supports_run_tool(self.tool, self.base, patch_tools=frozenset(), process_tools=frozenset()))
        self.assertFalse(supports_run_tool(self.tool, {**self.base, "cancellation": "process_tree"},
                                           patch_tools=frozenset({key}), process_tools=frozenset()))
