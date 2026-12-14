"""Stable contracts for native tool adapters.

These bindings are trusted composition data. They identify the exact tool
definition and implementation that an adapter is allowed to execute.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from contracts.validation import loads, validate
from devflow.tools.validation import canonical_bytes, validate_harness

ReadOperation = Literal["list_files", "read_file", "search_text"]


@dataclass(frozen=True, slots=True)
class NativeReadBinding:
    """Exact composition-owned binding for a read-only native tool."""

    tool: bytes
    operation: ReadOperation
    handler_key: str
    implementation_digest: str

    def __post_init__(self) -> None:
        validate_harness("ToolRef", loads(self.tool))
        if self.operation not in ("list_files", "read_file", "search_text"):
            raise ValueError("Only native read observations are supported")
        validate("common.schema.json", self.implementation_digest, "Hash", version=2)


@dataclass(frozen=True, slots=True)
class NativePatchBinding:
    tool: bytes
    handler_key: str
    implementation_digest: str
    operation: Literal["apply_patch", "write_file", "edit_file"] = "apply_patch"

    def __post_init__(self) -> None:
        if type(self.tool) is not bytes:
            raise TypeError("An immutable exact patch ToolRef is required")
        tool = loads(self.tool)
        validate_harness("ToolRef", tool)
        if (canonical_bytes(tool) != self.tool or self.operation not in {"apply_patch", "write_file", "edit_file"}
                or self.operation != "apply_patch" and tool["tool_id"] != "native." + self.operation):
            raise ValueError("An exact named patch binding is required")
        validate("common.schema.json", self.implementation_digest, "Hash", version=2)
        validate("common.schema.json", self.handler_key, "Id", version=2)


@dataclass(frozen=True, slots=True)
class NativeProcessBinding:
    tool: bytes
    handler_key: str
    implementation_digest: str

    def __post_init__(self) -> None:
        validate_harness("ToolRef", loads(self.tool))
        validate("common.schema.json", self.handler_key, "Id", version=2)
        validate("common.schema.json", self.implementation_digest, "Hash", version=2)
