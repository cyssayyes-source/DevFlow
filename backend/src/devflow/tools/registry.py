"""Immutable definition resolution; management transactions remain in runtime."""

from __future__ import annotations

from copy import deepcopy
from threading import RLock
from typing import Callable

from contracts.validation import ContractError, loads
from devflow.runtime.ports.tools import ModelToolExposure, ToolAvailability, ToolCatalogSnapshot, ToolDefinition, ToolRef

from .validation import ArtifactReader, SchemaCatalog, digest, read_artifact, validate_harness


class ToolRegistry:
    def __init__(self, reader: ArtifactReader, availability: Callable[[ToolRef], ToolAvailability]) -> None:
        self._reader = reader
        self._availability = availability
        self.schemas = SchemaCatalog(reader)
        self._definitions: dict[tuple[str, int], tuple[ToolRef, ToolDefinition]] = {}
        self._lock = RLock()

    def register(self, tool: ToolRef) -> ToolRef:
        """Load persisted material and return its canonical ref; never enable it."""
        validate_harness("ToolRef", tool)
        tool = deepcopy(tool)
        definition = loads(read_artifact(self._reader, tool["definition_ref"], 262144))
        validate_harness("ToolDefinition", definition)
        if tool["tool_id"] != definition["tool_id"] or tool["version"] != definition["version"] or digest(definition) != tool["definition_digest"]:
            raise ContractError("Tool definition binding mismatch", "TOOL_DEFINITION_MISMATCH")
        with self._lock:
            key = (tool["tool_id"], tool["version"])
            existing = self._definitions.get(key)
            if existing is not None:
                if existing[0]["definition_digest"] != tool["definition_digest"]:
                    raise ContractError("Tool version cannot be replaced", "TOOL_VERSION_CONFLICT")
                return deepcopy(existing[0])
            if len(self._definitions) >= 1024:
                raise ContractError("Tool registry is full", "TOOL_CATALOG_LIMIT")
            self.schemas.compile(definition["input_schema"])
            self.schemas.compile(definition["output_schema"])
            self._definitions[key] = (tool, deepcopy(definition))
        return deepcopy(tool)

    def definition(self, tool: ToolRef) -> ToolDefinition:
        validate_harness("ToolRef", tool)
        with self._lock:
            existing = self._definitions.get((tool["tool_id"], tool["version"]))
            if existing is None or existing[0] != tool:
                raise ContractError("Unknown exact tool definition", "UNKNOWN_TOOL_VERSION")
            return deepcopy(existing[1])

    def availability(self, tool: ToolRef) -> ToolAvailability:
        self.definition(tool)
        state = self._availability(deepcopy(tool))
        validate_harness("ToolAvailability", state)
        if state["tool"] != tool:
            raise ContractError("Availability binding mismatch")
        return deepcopy(state)

    def resolve(self, catalog: ToolCatalogSnapshot, tool: ToolRef) -> ToolDefinition:
        validate_harness("ToolCatalogSnapshot", catalog)
        manifest = loads(read_artifact(self._reader, catalog["manifest_ref"], 1048576))
        validate_harness("ToolCatalogManifest", manifest)
        ids = [entry["tool_id"] for entry in manifest["tools"]]
        if len(set(ids)) != len(ids) or manifest["catalog_id"] != catalog["catalog_id"] or manifest["version"] != catalog["version"] or digest(manifest) != catalog["catalog_digest"]:
            raise ContractError("Invalid tool catalog binding", "TOOL_CATALOG_MISMATCH")
        if tool not in manifest["tools"]:
            raise ContractError("Tool is absent from fixed catalog", "TOOL_NOT_EXPOSED")
        return self.definition(tool)

    def resolve_exposure(self, exposure: ModelToolExposure, provider_name: str) -> ToolRef:
        validate_harness("ModelToolExposure", exposure)
        names = [entry["provider_name"] for entry in exposure["entries"]]
        ids = [entry["tool"]["tool_id"] for entry in exposure["entries"]]
        if len(set(names)) != len(names) or len(set(ids)) != len(ids):
            raise ContractError("Ambiguous model tool exposure", "TOOL_EXPOSURE_COLLISION")
        for entry in exposure["entries"]:
            self.resolve(exposure["catalog"], entry["tool"])
        for entry in exposure["entries"]:
            if entry["provider_name"] == provider_name:
                return deepcopy(entry["tool"])
        raise ContractError("Unknown model tool name", "TOOL_NOT_EXPOSED")
