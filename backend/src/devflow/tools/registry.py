"""Immutable definition resolution; management transactions remain in runtime."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from threading import RLock
from typing import Any, Callable, cast

from contracts.validation import ContractError, loads
from devflow.runtime.ports.tools import ModelToolExposure, ToolAvailability, ToolCatalogSnapshot, ToolDefinition, ToolRef

from .validation import ArtifactReader, SchemaCatalog, digest, read_artifact, validate_harness


ProjectionVerifier = Callable[[str, str, ToolDefinition, dict[str, Any]], bool]


@dataclass(frozen=True)
class VerifiedProviderExposure:
    provider_name: str
    tool: ToolRef
    schema: dict[str, Any]


class ToolRegistry:
    def __init__(self, reader: ArtifactReader, availability: Callable[[ToolRef], ToolAvailability],
                 *, schemas: SchemaCatalog | None = None) -> None:
        self._reader = reader
        self._availability = availability
        self.schemas = schemas or SchemaCatalog(reader)
        self._definitions: dict[tuple[str, int], tuple[ToolRef, ToolDefinition]] = {}
        self._lock = RLock()

    def register(self, tool: ToolRef) -> ToolRef:
        """Load persisted material and return its canonical ref; never enable it."""
        tool = deepcopy(tool)
        definition = self.inspect_definition(tool)
        with self._lock:
            key = (tool["tool_id"], tool["version"])
            existing = self._definitions.get(key)
            if existing is not None:
                if existing[0]["definition_digest"] != tool["definition_digest"]:
                    raise ContractError("Tool version cannot be replaced", "TOOL_VERSION_CONFLICT")
                return deepcopy(existing[0])
            if len(self._definitions) >= 1024:
                raise ContractError("Tool registry is full", "TOOL_CATALOG_LIMIT")
            self._definitions[key] = (tool, definition)
        return deepcopy(tool)

    def inspect_definition(self, tool: ToolRef) -> ToolDefinition:
        """Verify a candidate without registering it or changing availability."""
        validate_harness("ToolRef", tool)
        tool = deepcopy(tool)
        definition = cast(ToolDefinition, loads(read_artifact(self._reader, tool["definition_ref"], 262144)))
        validate_harness("ToolDefinition", definition)
        if tool["tool_id"] != definition["tool_id"] or tool["version"] != definition["version"] or digest(definition) != tool["definition_digest"]:
            raise ContractError("Tool definition binding mismatch", "TOOL_DEFINITION_MISMATCH")
        with self._lock:
            self.schemas.document(definition["input_schema"])
            self.schemas.document(definition["output_schema"])
        return deepcopy(definition)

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

    def catalog_tools(self, catalog: ToolCatalogSnapshot) -> tuple[ToolRef, ...]:
        """Read exact fixed membership; current availability remains independent."""
        validate_harness("ToolCatalogSnapshot", catalog)
        catalog = deepcopy(catalog)
        manifest = loads(read_artifact(self._reader, catalog["manifest_ref"], 1048576))
        validate_harness("ToolCatalogManifest", manifest)
        ids = [entry["tool_id"] for entry in manifest["tools"]]
        if len(set(ids)) != len(ids) or manifest["catalog_id"] != catalog["catalog_id"] or manifest["version"] != catalog["version"] or digest(manifest) != catalog["catalog_digest"]:
            raise ContractError("Invalid tool catalog binding", "TOOL_CATALOG_MISMATCH")
        return tuple(deepcopy(manifest["tools"]))

    def require_catalog_tools(self, catalog: ToolCatalogSnapshot, tools: tuple[ToolRef, ...]) -> None:
        members = self.catalog_tools(catalog)
        if any(tool not in members for tool in tools):
            raise ContractError("Tool is absent from fixed catalog", "TOOL_NOT_EXPOSED")

    def resolve(self, catalog: ToolCatalogSnapshot, tool: ToolRef) -> ToolDefinition:
        self.require_catalog_tools(catalog, (tool,))
        return self.definition(tool)

    def resolve_exposure(self, exposure: ModelToolExposure, provider_name: str) -> ToolRef:
        """Resolve identity only; provider projections require provider_exposures."""
        validate_harness("ModelToolExposure", exposure)
        names = [entry["provider_name"] for entry in exposure["entries"]]
        ids = [entry["tool"]["tool_id"] for entry in exposure["entries"]]
        if len(set(names)) != len(names) or len(set(ids)) != len(ids):
            raise ContractError("Ambiguous model tool exposure", "TOOL_EXPOSURE_COLLISION")
        tools = self.catalog_tools(exposure["catalog"])
        for entry in exposure["entries"]:
            if entry["tool"] not in tools:
                raise ContractError("Tool is absent from fixed catalog", "TOOL_NOT_EXPOSED")
            self.definition(entry["tool"])
        for entry in exposure["entries"]:
            if entry["provider_name"] == provider_name:
                return deepcopy(entry["tool"])
        raise ContractError("Unknown model tool name", "TOOL_NOT_EXPOSED")

    def provider_exposures(self, exposure: ModelToolExposure, *, expected_profile_digest: str,
                           verify_projection: ProjectionVerifier) -> tuple[VerifiedProviderExposure, ...]:
        """Read every fixed projection with B's trusted profile-specific verifier.

        T checks immutable artifacts/catalog membership. B must verify a lossless
        conversion of the original input schema and the exact provider name; no
        fallback verifier or projection inferred from a tool name is supplied.
        """
        validate_harness("ModelToolExposure", exposure)
        exposure = deepcopy(exposure)
        if exposure["profile_digest"] != expected_profile_digest or not callable(verify_projection):
            raise ContractError("Provider exposure profile mismatch", "TOOL_EXPOSURE_PROFILE_MISMATCH")
        names = [entry["provider_name"] for entry in exposure["entries"]]
        identities = [entry["tool"]["tool_id"] for entry in exposure["entries"]]
        if len(set(names)) != len(names) or len(set(identities)) != len(identities):
            raise ContractError("Ambiguous model tool exposure", "TOOL_EXPOSURE_COLLISION")
        # Validate the catalog even for roles with no exposed execution tools.
        catalog = exposure["catalog"]
        tools = self.catalog_tools(catalog)
        verified: list[VerifiedProviderExposure] = []
        total = 0
        for entry in exposure["entries"]:
            if entry["tool"] not in tools:
                raise ContractError("Tool is absent from fixed catalog", "TOOL_NOT_EXPOSED")
            definition = self.definition(entry["tool"])
            reference = entry["provider_schema_ref"]
            total += reference["size_bytes"]
            if total > 1048576:
                raise ContractError("Provider schema set exceeds limit", "TOOL_PAYLOAD_TOO_LARGE")
            schema = loads(read_artifact(self._reader, reference, 65536))
            if type(schema) is not dict:
                raise ContractError("Provider schema must be an object", "TOOL_SCHEMA_UNSUPPORTED")
            try:
                accepted = verify_projection(expected_profile_digest, entry["provider_name"],
                                             deepcopy(definition), deepcopy(schema))
            except Exception as exc:
                raise ContractError("Provider projection is incompatible", "TOOL_SCHEMA_UNSUPPORTED") from exc
            if accepted is not True:
                raise ContractError("Provider projection is incompatible", "TOOL_SCHEMA_UNSUPPORTED")
            verified.append(VerifiedProviderExposure(entry["provider_name"], deepcopy(entry["tool"]), schema))
        return tuple(verified)
