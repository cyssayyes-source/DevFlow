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
from devflow.runtime.local_index_bindings import IndexContextProvider
from devflow.runtime.local_index_catalog import LocalIndexCatalog
from devflow.runtime.observation_bindings import ObservationBinding
from devflow.runtime.observation_catalog import NativeObservationCatalog
from devflow.runtime.native_skill_catalog import NativeSkillCatalog
from devflow.runtime.patches import NativePatchBinding
from devflow.application.common.errors import StorageError
from devflow.runtime.ports.tools import ArtifactRef, ToolCatalogSnapshot, ToolDefinition, ToolRef
from devflow.runtime.processes import NativeProcessBinding
from devflow.runtime.tools import NativeReadBinding
from devflow.runtime.text_patch_catalog import NativeTextPatchCatalog
from devflow.tools.validation import canonical_bytes, digest, validate_harness


_OWNER = "devflow_native_agent"
_VERSION = 5
_INDEX_VERSION = 6
_VERSIONS = {"list_files": 15, "read_file": 15, "search_text": 15, "apply_patch": 13,
             "execute_process": 12, "list_directory": 6, "write_file": 5, "edit_file": 5}
_INDEX_VERSIONS = {"build_index": 4, "parse_symbols": 4, "semantic_search": 4}
_SKILL_VERSIONS = {"search_skills": 2, "read_skill": 2}


@dataclass(frozen=True, slots=True)
class InstalledAgentCatalog:
    bindings: tuple[NativeReadBinding, ...]
    patch_binding: NativePatchBinding
    process_binding: NativeProcessBinding
    _snapshot: bytes
    text_bindings: tuple[NativePatchBinding, ...] = ()
    observation_bindings: tuple[ObservationBinding, ...] = ()
    index_bindings: tuple[ObservationBinding, ...] = ()
    skill_bindings: tuple[ObservationBinding, ...] = ()

    def __post_init__(self) -> None:
        if (type(self.bindings) is not tuple or len(self.bindings) != 3
                or any(type(item) is not NativeReadBinding or type(item.tool) is not bytes for item in self.bindings)
                or {item.operation for item in self.bindings} != {"list_files", "read_file", "search_text"}
                or type(self.patch_binding) is not NativePatchBinding or type(self.patch_binding.tool) is not bytes
                or type(self.process_binding) is not NativeProcessBinding or type(self.process_binding.tool) is not bytes
                or type(self._snapshot) is not bytes
                or type(self.text_bindings) is not tuple or len(self.text_bindings) != 2
                or any(type(item) is not NativePatchBinding for item in self.text_bindings)
                or {item.operation for item in self.text_bindings} != {"write_file", "edit_file"}
                or type(self.observation_bindings) is not tuple or len(self.observation_bindings) != 1
                or any(type(item) is not ObservationBinding for item in self.observation_bindings)):
            raise ValueError("Exact native agent bindings are required")
        if (type(self.index_bindings) is not tuple or self.index_bindings and
                (len(self.index_bindings) != 3 or any(type(item) is not ObservationBinding for item in self.index_bindings)
                 or {item.reference()["tool_id"].removeprefix("native.") for item in self.index_bindings}
                    != set(_INDEX_VERSIONS))):
            raise ValueError("Exact independent index bindings are required")
        if (type(self.skill_bindings) is not tuple or len(self.skill_bindings) != 2
                or {item.reference()["tool_id"].removeprefix("native.") for item in self.skill_bindings}
                    != set(_SKILL_VERSIONS)
                or any(type(item) is not ObservationBinding for item in self.skill_bindings)):
            raise ValueError("Exact Skill tool bindings are required")
        snapshot = self.snapshot
        validate_harness("ToolCatalogSnapshot", snapshot)
        if snapshot["catalog_id"] != _OWNER or snapshot["version"] != (_INDEX_VERSION if self.index_bindings else _VERSION):
            raise ValueError("The native agent catalog identity is required")
        for operation, tool in self.tools.items():
            validate_harness("ToolRef", tool)
            if tool["tool_id"] != "native." + operation or tool["version"] != {**_VERSIONS, **_INDEX_VERSIONS, **_SKILL_VERSIONS}[operation]:
                raise ValueError("The native agent publication versions are required")

    @property
    def snapshot(self) -> ToolCatalogSnapshot:
        return cast(ToolCatalogSnapshot, loads(self._snapshot))

    @property
    def tools(self) -> dict[str, ToolRef]:
        tools: dict[str, ToolRef] = {item.operation: cast(ToolRef, loads(item.tool)) for item in self.bindings}
        tools.update({item.operation: cast(ToolRef, loads(item.tool)) for item in self.text_bindings})
        tools.update({item.reference()["tool_id"].removeprefix("native."): item.reference()
                      for item in (*self.observation_bindings, *self.index_bindings, *self.skill_bindings)})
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

    def install(self, *, created_at: str, index_context: IndexContextProvider | None = None) -> InstalledAgentCatalog:
        read = NativeReadCatalog(self._database, self._store)
        patch = NativePatchCatalog(self._database, self._store)
        process = NativeProcessCatalog(self._database, self._store)
        text = NativeTextPatchCatalog(self._database, self._store)
        observations = NativeObservationCatalog(self._database, self._store)
        skills = NativeSkillCatalog(self._database, self._store)
        reads = read.install(created_at=created_at)
        patch_tool = patch.install(created_at=created_at)
        process_tool = process.install(created_at=created_at)
        text_tools = text.install(created_at=created_at)
        observation_tools = observations.install(created_at=created_at)
        skill_tools = skills.install(created_at=created_at)
        index = None if index_context is None else LocalIndexCatalog(self._database, self._store)
        indexed = None if index is None or index_context is None else index.install(index_context, created_at=created_at)
        version = _VERSION if indexed is None else _INDEX_VERSION
        if (any(tool["version"] != 14 for tool in reads.tools.values())
                or patch_tool.tool["version"] != 12 or process_tool.tool["version"] != 11
                or any(tool["version"] != 4 for tool in text_tools.tools.values())
                or any(tool["version"] != 5 for tool in observation_tools.tools.values())
                or (indexed is not None and any(binding.reference()["version"] != 3 for binding in indexed.bindings))
                or any(tool["version"] != 1 for tool in skill_tools.tools.values())):
            raise StorageError("NATIVE_AGENT_COMPONENT_VERSION_CHANGED")
        evidence = self._publish({"kind": "native_agent_installation", "version": version,
            "initial_availability": "disabled", "components": [reads.snapshot, patch_tool.snapshot,
                process_tool.snapshot, text_tools.snapshot, observation_tools.snapshot, skill_tools.snapshot]
                + ([] if indexed is None else [indexed.snapshot])},
            created_at)
        bindings = tuple(replace(item, tool=canonical_bytes(self._tool(read.metadata,
            cast(ToolRef, loads(item.tool)), version=_VERSIONS[item.operation], evidence=evidence, created_at=created_at)))
            for item in reads.bindings)
        patch_binding = replace(patch_tool.binding, tool=canonical_bytes(self._tool(patch.metadata,
            patch_tool.tool, version=_VERSIONS["apply_patch"], evidence=evidence, created_at=created_at)))
        process_binding = replace(process_tool.binding, tool=canonical_bytes(self._tool(process.metadata,
            process_tool.tool, version=_VERSIONS["execute_process"], evidence=evidence, created_at=created_at)))
        text_bindings = tuple(replace(item, tool=canonical_bytes(self._tool(text.metadata,
            cast(ToolRef, loads(item.tool)), version=_VERSIONS[item.operation], evidence=evidence, created_at=created_at)))
            for item in text_tools.bindings)
        observation_bindings = []
        for item in observation_tools.bindings:
            original = item.reference()
            tool = self._tool(observations.metadata, original,
                version=_VERSIONS[original["tool_id"].removeprefix("native.")], evidence=evidence, created_at=created_at)
            observation_bindings.append(replace(item, tool=canonical_bytes(tool),
                definition=canonical_bytes(self.metadata.definition(tool))))
        index_bindings = []
        if indexed is not None and index is not None:
            for item in indexed.bindings:
                original = item.reference()
                tool = self._tool(index.metadata, original,
                    version=_INDEX_VERSIONS[original["tool_id"].removeprefix("native.")],
                    evidence=evidence, created_at=created_at)
                index_bindings.append(replace(item, tool=canonical_bytes(tool),
                    definition=canonical_bytes(self.metadata.definition(tool))))
        skill_bindings = []
        for item in skill_tools.bindings:
            original = item.reference()
            tool = self._tool(skills.metadata, original,
                version=_SKILL_VERSIONS[original["tool_id"].removeprefix("native.")], evidence=evidence, created_at=created_at)
            skill_bindings.append(replace(item, tool=canonical_bytes(tool),
                definition=canonical_bytes(self.metadata.definition(tool))))
        tools = [loads(item.tool) for item in bindings]
        tools.extend(loads(item.tool) for item in text_bindings)
        tools.extend(loads(item.tool) for item in observation_bindings)
        tools.extend(loads(item.tool) for item in index_bindings)
        tools.extend(loads(item.tool) for item in skill_bindings)
        tools += [loads(patch_binding.tool), loads(process_binding.tool)]
        manifest = {"catalog_id": _OWNER, "version": version, "tools": tools}
        validate_harness("ToolCatalogManifest", manifest)
        snapshot: ToolCatalogSnapshot = {"catalog_id": _OWNER, "version": version,
            "catalog_digest": digest(manifest), "manifest_ref": self._publish(manifest, created_at)}
        return InstalledAgentCatalog(bindings, patch_binding, process_binding, canonical_bytes(snapshot),
            text_bindings, tuple(observation_bindings), tuple(index_bindings), tuple(skill_bindings))
