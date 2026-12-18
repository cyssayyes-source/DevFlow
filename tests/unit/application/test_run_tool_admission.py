"""Run-wide execution-mode, availability and capability policy."""

import unittest
from typing import cast

from devflow.application.runs.tool_admission import is_tool_admissible_for_run
from devflow.tools.types import ToolDefinition, ToolRef


class RunToolAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.tool = cast(ToolRef, {"tool_id": "native.read", "version": 1})
        self.definition = cast(ToolDefinition, {
            "execution_modes": ["controlled_local"],
            "required_capabilities": ["workspace_read"],
        })
        self.values = {
            "availability_status": "enabled",
            "capabilities": frozenset({"workspace_read", "workspace_write"}),
            "supports_tool": lambda _tool, _definition: True,
        }

    def test_admits_enabled_supported_tool_with_required_capabilities(self):
        self.assertTrue(is_tool_admissible_for_run(self.tool, self.definition, **self.values))

    def test_rejects_unavailable_tool(self):
        self.assertFalse(is_tool_admissible_for_run(
            self.tool, self.definition, **dict(self.values, availability_status="revoked")
        ))

    def test_rejects_tool_outside_controlled_local_mode(self):
        definition = cast(ToolDefinition, {**self.definition, "execution_modes": ["isolated_container"]})
        self.assertFalse(is_tool_admissible_for_run(self.tool, definition, **self.values))

    def test_rejects_missing_required_capability(self):
        values = dict(self.values, capabilities=frozenset({"workspace_read"}))
        definition = cast(ToolDefinition, {**self.definition, "required_capabilities": ["workspace_write"]})
        self.assertFalse(is_tool_admissible_for_run(self.tool, definition, **values))

    def test_rejects_tool_binding_disallowed_by_run_policy(self):
        values = dict(self.values, supports_tool=lambda _tool, _definition: False)
        self.assertFalse(is_tool_admissible_for_run(self.tool, self.definition, **values))


if __name__ == "__main__":
    unittest.main()
