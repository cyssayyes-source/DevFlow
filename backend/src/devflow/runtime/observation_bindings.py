"""Trusted synchronous observations; no scheduling, storage or authorization."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, cast, runtime_checkable

from contracts.validation import loads, validate
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.tools import ToolDefinition, ToolRef
from devflow.tools.executor import ExecutionControl
from devflow.tools.native_types import FileAccessGuard, NativeObservation
from devflow.tools.readonly import ReadOnlyLimits
from devflow.tools.validation import canonical_bytes, digest, validate_harness


AccessGuard = FileAccessGuard


class ObservationHandler(Protocol):
    def observe(self, workspace: WindowsWorkspace, arguments: dict[str, Any], *,
                access_guard: AccessGuard, control: ExecutionControl,
                limits: ReadOnlyLimits) -> NativeObservation:
        """Finish all original work before returning or raising; never detach I/O."""
        ...


@runtime_checkable
class AsyncObservationHandler(Protocol):
    async def observe_async(self, workspace: WindowsWorkspace, arguments: dict[str, Any], *,
                            access_guard: AccessGuard, control: ExecutionControl,
                            limits: ReadOnlyLimits) -> NativeObservation:
        """Drain the original asynchronous reader before returning or raising."""
        ...


@dataclass(frozen=True, slots=True)
class ObservationBinding:
    tool: bytes
    definition: bytes
    profile_id: str
    scope_field: str | None
    item_limit_field: str | None
    integer_fields: tuple[str, ...]
    factory: Callable[[], ObservationHandler] = field(repr=False, compare=False)
    argument_cursor: str | None = None
    result_cursor: str | None = None
    async_dispatch: bool = False
    factory_for: Callable[[GraphIdentity], ObservationHandler] | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.tool) is not bytes or type(self.definition) is not bytes:
            raise TypeError("Immutable exact observation documents are required")
        tool, definition = loads(self.tool), loads(self.definition)
        validate_harness("ToolRef", tool)
        validate_harness("ToolDefinition", definition)
        if (canonical_bytes(tool) != self.tool or canonical_bytes(definition) != self.definition
                or digest(definition) != tool["definition_digest"]
                or definition["tool_id"] != tool["tool_id"] or definition["version"] != tool["version"]
                or definition["origin"]["kind"] != "native"
                or definition["recovery_class"] != "read_only" or definition["cancellation"] != "cooperative"
                or definition["execution_modes"] != ["controlled_local"]
                or definition["required_capabilities"] != ["workspace_read"]):
            raise ValueError("An exact cooperative read-only native definition is required")
        for value in (self.profile_id,):
            validate("common.schema.json", value, "Id", version=2)
        if self.scope_field is not None:
            validate("common.schema.json", self.scope_field, "Id", version=2)
        if self.item_limit_field is not None:
            validate("common.schema.json", self.item_limit_field, "Id", version=2)
        if (type(self.integer_fields) is not tuple or len(self.integer_fields) > 16
                or len(set(self.integer_fields)) != len(self.integer_fields)
                or self.item_limit_field is not None and self.item_limit_field not in self.integer_fields
                or not callable(self.factory)):
            raise ValueError("A bounded observation argument policy and factory are required")
        if type(self.async_dispatch) is not bool or self.factory_for is not None and not callable(self.factory_for):
            raise ValueError("An explicit observation dispatch policy is required")
        for value in self.integer_fields:
            validate("common.schema.json", value, "Id", version=2)
        for cursor in (self.argument_cursor, self.result_cursor):
            if cursor is not None:
                validate("common.schema.json", cursor, "Id", version=2)

    @property
    def handler_key(self) -> str:
        origin = self.document()["origin"]
        assert origin["kind"] == "native"
        return origin["handler_key"]

    @property
    def implementation_digest(self) -> str:
        origin = self.document()["origin"]
        assert origin["kind"] == "native"
        return origin["implementation_digest"]

    def reference(self) -> ToolRef:
        return cast(ToolRef, loads(self.tool))

    def document(self) -> ToolDefinition:
        return cast(ToolDefinition, loads(self.definition))


class DirectoryObservation:
    """Keep T's cursor key while replacing authority for each original call."""

    def __init__(self) -> None:
        from devflow.tools.directory_search import DirectorySearchTools

        self._native: DirectorySearchTools | None = None

    def observe(self, workspace: WindowsWorkspace, arguments: dict[str, Any], *,
                access_guard: AccessGuard, control: ExecutionControl,
                limits: ReadOnlyLimits) -> NativeObservation:
        from devflow.tools.directory_search import DirectorySearchTools

        if self._native is None:
            self._native = DirectorySearchTools(workspace, access_guard=access_guard,
                checkpoint=control.check, limits=limits)
        else:
            self._native.workspace = workspace
            self._native.access_guard = access_guard
            self._native.checkpoint = control.check
            self._native.limits = limits
        return self._native.list_directory(arguments)
