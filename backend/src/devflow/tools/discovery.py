"""Bounded discovery from trusted references, without imports or activation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from contracts.validation import ContractError, loads
from devflow.runtime.ports.tools import ToolAvailability, ToolCatalogSnapshot, ToolDefinition, ToolRef

from .registry import ToolRegistry
from .validation import canonical_bytes


@dataclass(frozen=True, slots=True)
class ToolCandidate:
    """An owned snapshot of verified material, not permission to execute it."""

    _tool: bytes
    _definition: bytes

    @property
    def tool(self) -> ToolRef:
        return cast(ToolRef, loads(self._tool))

    @property
    def definition(self) -> ToolDefinition:
        return cast(ToolDefinition, loads(self._definition))


@dataclass(frozen=True, slots=True)
class CatalogAvailability:
    candidate: ToolCandidate
    _availability: bytes

    @property
    def availability(self) -> ToolAvailability:
        return cast(ToolAvailability, loads(self._availability))


class TrustedToolDiscovery:
    """Bootstrap supplies exact refs from trusted configuration/artifact storage.

    This class does not enumerate repository modules, import Python, start MCP
    servers, register candidates, select model tools, or enable any definition.
    Management still validates and commits candidates through A's transaction.
    """

    def __init__(self, registry: ToolRegistry, *, max_tools: int = 1024) -> None:
        if type(max_tools) is not int or not 1 <= max_tools <= 1024:
            raise ValueError("Invalid discovery tool limit")
        self._registry = registry
        self._maximum = max_tools

    def discover(self, references: tuple[ToolRef, ...]) -> tuple[ToolCandidate, ...]:
        if type(references) is not tuple or len(references) > self._maximum:
            raise ContractError("Discovery exceeds trusted directory limit", "TOOL_CATALOG_LIMIT")
        # Freeze once so validation and inspection observe the same caller data.
        snapshots = tuple(canonical_bytes(tool, 4096) for tool in references)
        candidates: list[ToolCandidate] = []
        identities: set[tuple[str, int]] = set()
        for snapshot in snapshots:
            tool = cast(ToolRef, loads(snapshot))
            definition = self._registry.inspect_definition(tool)
            if definition["origin"]["kind"] != "native":
                raise ContractError("Local discovery requires a native origin", "TOOL_DISCOVERY_ORIGIN_MISMATCH")
            identity = tool["tool_id"], tool["version"]
            if identity in identities:
                raise ContractError("Duplicate trusted directory identity", "TOOL_CATALOG_COLLISION")
            identities.add(identity)
            candidates.append(ToolCandidate(snapshot, canonical_bytes(definition, 262144)))
        return tuple(candidates)

    def catalog_availability(self, catalog: ToolCatalogSnapshot) -> tuple[CatalogAvailability, ...]:
        """Report live availability without changing fixed Run membership.

        This is an informational view, not an atomic admission snapshot. The
        authoritative availability check remains in begin_tool's transaction.
        """
        references = self._registry.catalog_tools(catalog)
        if len(references) > self._maximum:
            raise ContractError("Catalog exceeds discovery limit", "TOOL_CATALOG_LIMIT")
        result: list[CatalogAvailability] = []
        for tool in references:
            candidate = ToolCandidate(canonical_bytes(tool), canonical_bytes(self._registry.definition(tool)))
            result.append(CatalogAvailability(candidate, canonical_bytes(self._registry.availability(tool))))
        return tuple(result)
