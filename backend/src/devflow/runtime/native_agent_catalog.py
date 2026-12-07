"""Explicit publication of reviewed read, patch and process tools under one owner."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import cast

from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.runtime.native_catalog import NativeReadCatalog, _NativeCatalogArtifacts
from devflow.runtime.native_patch_catalog import NativePatchCatalog
from devflow.runtime.native_process_catalog import NativeProcessCatalog
from devflow.runtime.patches import NativePatchBinding
from devflow.runtime.ports.storage import StorageError
from devflow.runtime.ports.tools import ArtifactRef, ToolCatalogSnapshot, ToolDefinition, ToolRef
from devflow.runtime.processes import NativeProcessBinding
from devflow.runtime.tools import NativeReadBinding
from devflow.tools.validation import canonical_bytes, digest, validate_harness


_OWNER = "devflow_native_agent"
_VERSION = 1
_VERSIONS = {"list_files": 9, "read_file": 9, "search_text": 9, "apply_patch": 7, "execute_process": 6}


@dataclass(frozen=True, slots=True)
class InstalledAgentCatalog:
    bindings: tuple[NativeReadBinding, ...]
    patch_binding: NativePatchBinding
    process_binding: NativeProcessBinding
    _snapshot: bytes

    def __post_init__(self) -> None:
        if (type(self.bindings) is not tuple or len(self.bindings) != 3
                or any(type(item) is not NativeReadBinding or type(item.tool) is not bytes for item in self.bindings)
                or {item.operation for item in self.bindings} != {"list_files", "read_file", "search_text"}
                or type(self.patch_binding) is not NativePatchBinding or type(self.patch_binding.tool) is not bytes
                or type(self.process_binding) is not NativeProcessBinding or type(self.process_binding.tool) is not bytes
                or type(self._snapshot) is not bytes):
            raise ValueError("Exact native agent bindings are required")
        snapshot = self.snapshot
        validate_harness("ToolCatalogSnapshot", snapshot)
        if snapshot["catalog_id"] != _OWNER or snapshot["version"] != _VERSION:
            raise ValueError("The native agent catalog identity is required")
        for operation, tool in self.tools.items():
            validate_harness("ToolRef", tool)
            if tool["tool_id"] != "native." + operation or tool["version"] != _VERSIONS[operation]:
                raise ValueError("The native agent publication versions are required")

    @property
    def snapshot(self) -> ToolCatalogSnapshot:
        return cast(ToolCatalogSnapshot, loads(self._snapshot))

    @property
    def tools(self) -> dict[str, ToolRef]:
        tools: dict[str, ToolRef] = {item.operation: cast(ToolRef, loads(item.tool)) for item in self.bindings}
        return dict(tools, apply_patch=cast(ToolRef, loads(self.patch_binding.tool)),
                    execute_process=cast(ToolRef, loads(self.process_binding.tool)))


class NativeAgentCatalog(_NativeCatalogArtifacts):
    """New immutable references, never a union or an availability grant.

    The caller holds the original data-directory lease. Component installers
    verify their exact implementation resources before any combined publication.
    Definition versions change; the original executable handler/digest does not.
    """

    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore) -> None:
        super().__init__(database, store, owner_id=_OWNER)
        self._store = store

    def _copy(self, source: SqliteToolMetadata, reference: ArtifactRef, created_at: str) -> ArtifactRef:
        return self._publish(loads(source.read_artifact(reference, 1048576)), created_at)

    def _tool(self, source: SqliteToolMetadata, original: ToolRef, *, version: int,
              evidence: ArtifactRef, created_at: str) -> ToolRef:
        verified = source.prepare_registration(original)
        definition = cast(ToolDefinition, loads(verified.definition))
        definition["version"] = version
        definition["description_ref"] = self._copy(source, definition["description_ref"], created_at)
        for schema in (definition["input_schema"], definition["output_schema"]):
            schema["document_ref"] = self._copy(source, schema["document_ref"], created_at)
        definition["effect_profile_ref"] = self._copy(source, definition["effect_profile_ref"], created_at)
        definition["permission_profile_ref"] = self._copy(source, definition["permission_profile_ref"], created_at)
        if definition["verifier_profile_ref"] is not None:
            definition["verifier_profile_ref"] = self._copy(source, definition["verifier_profile_ref"], created_at)
        tool: ToolRef = {"tool_id": definition["tool_id"], "version": version,
            "definition_digest": digest(definition), "definition_ref": self._publish(definition, created_at)}
        prepared = self.metadata.prepare_registration(tool)
        with self._database.transaction() as tx:
            if self.metadata.register(tx, prepared, evidence_ref=evidence, created_at=created_at) != tool:
                raise StorageError("Native agent version is bound to another exact reference")
            tx.commit()
        return tool

    def install(self, *, created_at: str) -> InstalledAgentCatalog:
        read = NativeReadCatalog(self._database, self._store)
        patch = NativePatchCatalog(self._database, self._store)
        process = NativeProcessCatalog(self._database, self._store)
        reads = read.install(created_at=created_at)
        patch_tool = patch.install(created_at=created_at)
        process_tool = process.install(created_at=created_at)
        if (any(tool["version"] != 8 for tool in reads.tools.values())
                or patch_tool.tool["version"] != 6 or process_tool.tool["version"] != 5):
            raise StorageError("NATIVE_AGENT_COMPONENT_VERSION_CHANGED")
        evidence = self._publish({"kind": "native_agent_installation", "version": _VERSION,
            "initial_availability": "disabled", "components": [reads.snapshot, patch_tool.snapshot, process_tool.snapshot]},
            created_at)
        bindings = tuple(replace(item, tool=canonical_bytes(self._tool(read.metadata,
            cast(ToolRef, loads(item.tool)), version=_VERSIONS[item.operation], evidence=evidence, created_at=created_at)))
            for item in reads.bindings)
        patch_binding = replace(patch_tool.binding, tool=canonical_bytes(self._tool(patch.metadata,
            patch_tool.tool, version=_VERSIONS["apply_patch"], evidence=evidence, created_at=created_at)))
        process_binding = replace(process_tool.binding, tool=canonical_bytes(self._tool(process.metadata,
            process_tool.tool, version=_VERSIONS["execute_process"], evidence=evidence, created_at=created_at)))
        tools = [loads(item.tool) for item in bindings] + [loads(patch_binding.tool), loads(process_binding.tool)]
        manifest = {"catalog_id": _OWNER, "version": _VERSION, "tools": tools}
        validate_harness("ToolCatalogManifest", manifest)
        snapshot: ToolCatalogSnapshot = {"catalog_id": _OWNER, "version": _VERSION,
            "catalog_digest": digest(manifest), "manifest_ref": self._publish(manifest, created_at)}
        return InstalledAgentCatalog(bindings, patch_binding, process_binding, canonical_bytes(snapshot))
