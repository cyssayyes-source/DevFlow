"""Run-scoped tool admission policy over trusted metadata observations."""

from collections.abc import Callable

from devflow.tools.types import ToolDefinition, ToolRef


def is_tool_admissible_for_run(
    tool: ToolRef,
    definition: ToolDefinition,
    *,
    availability_status: str,
    capabilities: frozenset[str],
    supports_tool: Callable[[ToolRef, ToolDefinition], bool],
) -> bool:
    """Check all fixed Run policies against one observed tool definition."""
    return (
        availability_status == "enabled"
        and supports_tool(tool, definition)
        and "controlled_local" in definition["execution_modes"]
        and set(definition["required_capabilities"]).issubset(capabilities)
    )
