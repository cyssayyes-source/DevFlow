"""Shared desktop startup and per-Run execution admission."""

from collections.abc import Callable, Set
from typing import Any

from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.runs.profiles import FrozenRunProfile
from devflow.tools.types import ToolCatalogSnapshot

GRAPH_VERSION = "devflow-run-graph-v1"
STATE_SCHEMA_VERSION = 3
_GENERIC = frozenset({
    (1, GRAPH_VERSION, STATE_SCHEMA_VERSION),
    (1, CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION),
})
_LOGICAL = frozenset({
    (2, LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION),
    (3, FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION),
})


def require_execution_profile(
    profile: FrozenRunProfile,
    *,
    logical: bool,
    capabilities: Set[str],
    require_current: Callable[[ProviderBinding], None],
    expected_catalog: ToolCatalogSnapshot | None = None,
) -> dict[str, Any]:
    """Check the frozen policy against live capabilities and provider revocations."""
    profile.require_current_instructions()
    value = profile.document()
    versions = _LOGICAL if logical else _GENERIC
    identity = (value["version"], value["graph_version"], value["state_schema_version"])
    if identity not in versions or not set(value["capabilities"]) <= capabilities:
        raise AdmissionDenied("EXECUTION_PROFILE_UNSUPPORTED")
    if expected_catalog is not None and value["tool_catalog"] != expected_catalog:
        raise AdmissionDenied("EXECUTION_TOOL_BINDING_MISMATCH")
    try:
        require_current(ProviderBinding(**value["provider_binding"]))
    except (ValueError, TypeError, KeyError) as error:
        raise StorageError("EXECUTION_CONFIGURATION_CORRUPT") from error
    return value
