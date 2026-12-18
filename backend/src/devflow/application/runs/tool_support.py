"""Run-level tool capability admission rules."""

from __future__ import annotations

from devflow.application.common.serialization import canonical_json
from devflow.tools.types import ToolDefinition, ToolRef


def supports_run_tool(
    tool: ToolRef,
    definition: ToolDefinition,
    *,
    patch_tools: frozenset[str],
    process_tools: frozenset[str],
) -> bool:
    """Check whether a catalog tool is permitted by the run's fixed bindings."""
    if definition["recovery_class"] == "read_only":
        return True
    tool_key = canonical_json(tool)
    patch = (
        tool_key in patch_tools
        and definition["recovery_class"] == "verifiable_write"
        and definition["origin"]["kind"] == "native"
        and definition["cancellation"] == "cooperative"
        and "workspace_write" in definition["required_capabilities"]
    )
    process = (
        tool_key in process_tools
        and definition["recovery_class"] == "non_replayable"
        and definition["origin"]["kind"] == "native"
        and definition["cancellation"] == "cooperative"
        and "process_execute" in definition["required_capabilities"]
    )
    return patch or process
