"""Authorization policy for catalog-backed read-only native calls."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import PureWindowsPath
from typing import Any, Protocol

from contracts.tools import validate_tool_arguments
from contracts.validation import ContractError
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.errors import AdmissionDenied
from devflow.workspaces.policy import is_permitted_workspace_path


class NativeReadRegistry(Protocol):
    """Catalog and schema capability needed to prepare one native read call."""

    schemas: Any

    def register(self, tool: Any) -> Any: ...

    def resolve(self, catalog: Any, tool: Any) -> Mapping[str, Any]: ...


class WorkspaceIdentity(Protocol):
    @property
    def volume(self) -> int: ...

    @property
    def file_id(self) -> int: ...


class WorkspaceProbe(Protocol):
    @property
    def root_identity(self) -> WorkspaceIdentity: ...


WorkspaceFactory = Callable[[str], WorkspaceProbe]


class NativeReadArtifactStore(Protocol):
    def read_internal(self, reference: ArtifactRef, *, run_id: str) -> bytes: ...


def validate_native_read_workspace(
    *,
    canonical_root: str,
    expected_root_identity: str,
    data_directory: str,
    run_id: str,
    source_reference: ArtifactRef,
    workspace_factory: WorkspaceFactory,
    artifact_store: NativeReadArtifactStore,
) -> None:
    """Bind read authorization to the registered workspace and raw source."""
    root = PureWindowsPath(canonical_root)
    data = PureWindowsPath(data_directory)
    if root == data or root in data.parents or data in root.parents:
        raise AdmissionDenied("CONTROL_DATA_WORKSPACE_OVERLAP")
    workspace = workspace_factory(canonical_root)
    actual_identity = f"{workspace.root_identity.volume}:{workspace.root_identity.file_id}"
    if actual_identity != expected_root_identity:
        raise AdmissionDenied("WORKSPACE_IDENTITY_CHANGED")
    artifact_store.read_internal(source_reference, run_id=run_id)
    if source_reference.classification != "restricted_raw":
        raise AdmissionDenied("TOOL_SOURCE_INVALID")


def prepare_native_read(
    registry: NativeReadRegistry,
    *,
    catalog: Any,
    tool: Any,
    arguments: dict[str, Any],
    handler_key: str,
    implementation_digest: str,
    operation: str,
) -> Mapping[str, Any]:
    """Resolve the exact catalog binding and authorize bounded read arguments."""
    registry.register(tool)
    definition = registry.resolve(catalog, tool)
    require_native_read_binding(
        definition=definition,
        handler_key=handler_key,
        implementation_digest=implementation_digest,
    )
    validate_tool_arguments(operation, 1, arguments)
    registry.schemas.validate(definition["input_schema"], arguments, definition["limits"]["max_argument_bytes"])
    authorize_native_read_arguments(arguments, definition)
    require_native_read_result_limit(definition)
    return definition


_COUNTERS = ("start_line", "max_lines", "max_entries", "max_matches")
_ITEM_LIMITS = ("max_lines", "max_entries", "max_matches")
_POLICY_VERSIONS = frozenset({"readonly-v1", "approved-patch-v1", "approved-process-v1"})


def require_native_read_policy(permission_preset: str, policy_rule_version: str) -> None:
    """Reject changed execution policy before inspecting the caller's arguments."""
    if permission_preset != "ask" or policy_rule_version not in _POLICY_VERSIONS:
        raise AdmissionDenied("POLICY_CHANGED")


def require_native_read_binding(
    *,
    definition: Mapping[str, Any],
    handler_key: str,
    implementation_digest: str,
) -> None:
    """Require the catalog entry to match the selected read-only implementation."""
    origin = definition["origin"]
    if (
        definition["recovery_class"] != "read_only"
        or origin != {
            "kind": "native",
            "handler_key": handler_key,
            "implementation_digest": implementation_digest,
        }
        or definition["cancellation"] != "cooperative"
    ):
        raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")


def authorize_native_read_arguments(arguments: dict[str, Any], definition: Mapping[str, Any]) -> None:
    """Enforce native counter bounds and workspace path restrictions."""
    for name in _COUNTERS:
        if name in arguments and type(arguments[name]) is not int:
            raise ContractError("Native counters must be integers")
    item_limit = definition["limits"]["max_items"]
    if any(arguments.get(name, 0) > item_limit for name in _ITEM_LIMITS):
        raise AdmissionDenied("TOOL_LIMIT_EXCEEDED")
    if not is_permitted_workspace_path(arguments["path"]):
        raise AdmissionDenied("FILE_ACCESS_DENIED")


def require_native_read_result_limit(definition: Mapping[str, Any]) -> None:
    """Require a catalog result budget large enough for the native envelope."""
    if definition["limits"]["max_result_bytes"] < 4096:
        raise AdmissionDenied("TOOL_LIMIT_EXCEEDED")
