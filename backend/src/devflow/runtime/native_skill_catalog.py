"""Versioned, initially-disabled Skill search/read tool definitions."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
from typing import Any, cast

from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.native_catalog import _NativeCatalogArtifacts, _object
from devflow.runtime.native_source_digest import GATEWAY_SOURCES, SOURCE_FORMAT, source_digest
from devflow.runtime.observation_bindings import DirectoryObservation, ObservationBinding
from devflow.application.common.errors import StorageError
from devflow.tools.types import ToolCatalogSnapshot, ToolDefinition, ToolRef
from devflow.tools.validation import canonical_bytes, digest, validate_harness


_OWNER = "devflow_native_skills"
_VERSION = 5
_PROFILE = "skill-tools-v1"
_OPERATIONS = ("search_skills", "read_skill")
_SOURCE_ID = {"type": "string", "minLength": 1, "maxLength": 64,
              }
_SKILL_ID = {"type": "string", "minLength": 3, "maxLength": 129,
             }
_HASH = {"type": "string", "minLength": 64, "maxLength": 64,
         }


@dataclass(frozen=True, slots=True)
class InstalledSkillTools:
    bindings: tuple[ObservationBinding, ObservationBinding]
    _snapshot: bytes

    @property
    def snapshot(self) -> ToolCatalogSnapshot:
        return cast(ToolCatalogSnapshot, loads(self._snapshot))

    @property
    def tools(self) -> dict[str, ToolRef]:
        return {binding.reference()["tool_id"].removeprefix("native."): binding.reference()
                for binding in self.bindings}


class NativeSkillCatalog(_NativeCatalogArtifacts):
    """Publish bounded metadata search and explicit content reading only."""

    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore) -> None:
        super().__init__(database, store, owner_id=_OWNER)

    @staticmethod
    def _schemas(operation: str) -> tuple[dict[str, Any], dict[str, Any]]:
        if operation == "search_skills":
            arguments = _object({"query": {"type": "string", "minLength": 1, "maxLength": 512},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, optional=("limit",))
            entry = _object({"skill_id": _SKILL_ID, "name": {"type": "string", "maxLength": 64},
                "description": {"type": "string", "maxLength": 1024}, "source_id": _SOURCE_ID,
                "definition_hash": _HASH})
            data = _object({"entries": {"type": "array", "maxItems": 20, "items": entry},
                "available_count": {"type": "integer", "minimum": 0, "maximum": 1600},
                "omitted_count": {"type": "integer", "minimum": 0, "maximum": 1600},
                "source_truncated": {"type": "boolean"}})
        else:
            arguments = _object({"skill_id": _SKILL_ID, "expected_definition_hash": _HASH,
                "resource_path": {"type": "string", "minLength": 1, "maxLength": 1024},
                "start_line": {"type": "integer", "minimum": 1, "maximum": 9007199254740991},
                "line_count": {"type": "integer", "minimum": 1, "maximum": 1000}},
                optional=("resource_path", "start_line", "line_count"))
            data = _object({"skill_id": _SKILL_ID, "source_id": _SOURCE_ID,
                "name": {"type": "string", "maxLength": 64}, "definition_hash": _HASH,
                "content_hash": _HASH, "content": {"type": "string", "maxLength": 65536},
                "size_bytes": {"type": "integer", "minimum": 0, "maximum": 65536},
                "resource_path": {"type": "string", "maxLength": 1024},
                "start_line": {"type": "integer", "minimum": 1, "maximum": 9007199254740991},
                "end_line": {"type": "integer", "minimum": 0, "maximum": 9007199254740991},
                "truncated": {"type": "boolean"}}, optional=("resource_path", "start_line", "end_line", "truncated"))
        output = _object({"data": {**data, "type": ["object", "null"]},
            "error_code": {"type": ["string", "null"], "minLength": 1, "maxLength": 128}})
        base = f"https://schemas.devflow.invalid/native-skills/v{_VERSION}/{operation}"
        arguments["$id"], output["$id"] = base + "/input", base + "/output"
        return arguments, output

    @staticmethod
    def _implementation(operation: str) -> str:
        package = files("devflow")
        source_names = (*GATEWAY_SOURCES, "runtime/observation_gateway.py", "runtime/observation_bindings.py",
            "application/skills/ports.py", "runtime/agent_sources.py", "runtime/native_skill_catalog.py", "skills/tool_observation.py",
            "skills/run_catalog.py", "skills/loader.py", "skills/registry.py",
            "infrastructure/workspace/windows.py")
        sources = {name: source_digest(package.joinpath(name).read_bytes()) for name in source_names}
        return digest({"implementation": "devflow.native.skills", "version": _VERSION,
            "operation": operation, "profile": _PROFILE, "source_format": SOURCE_FORMAT, "sources": sources})

    def install(self, *, created_at: str) -> InstalledSkillTools:
        evidence = self._publish({"kind": "native_skill_tools_installation", "version": _VERSION,
            "initial_availability": "disabled", "permissions": "registered_skill_roots_read_only"}, created_at)
        effect = self._publish({"kind": "read_only", "writes": False, "processes": False,
            "external_network": False}, created_at)
        permission = self._publish({"permission_preset": "ask", "execution_policy": "readonly-v1",
            "requires_runtime_reservation": True, "scope": "Run_frozen_Skill_catalog"}, created_at)
        descriptions = {"search_skills": "Search available Skill metadata in this Run's frozen catalog. Does not read Skill bodies.",
            "read_skill": "Read one exact Skill definition or an explicitly named text resource from this Run's frozen catalog."}
        bindings = []
        tools = []
        for operation in _OPERATIONS:
            arguments, output = self._schemas(operation)
            implementation = self._implementation(operation)
            handler_key = f"devflow_native_{operation}_v{_VERSION}"
            definition: ToolDefinition = {"tool_id": "native." + operation, "version": _VERSION,
                "origin": {"kind": "native", "handler_key": handler_key, "implementation_digest": implementation},
                "description_ref": self._publish({"description": descriptions[operation]}, created_at),
                "input_schema": self._schema(arguments, created_at), "output_schema": self._schema(output, created_at),
                "required_capabilities": ["workspace_read"], "effect_profile_ref": effect,
                "permission_profile_ref": permission, "recovery_class": "read_only", "verifier_profile_ref": None,
                "execution_modes": ["controlled_local"], "cancellation": "cooperative",
                "limits": {"timeout_ms": 30000, "max_argument_bytes": 16384,
                    "max_result_bytes": 200000, "max_artifact_bytes": 1048576,
                    "max_items": 20 if operation == "search_skills" else 1000}}
            tool: ToolRef = {"tool_id": definition["tool_id"], "version": _VERSION,
                "definition_digest": digest(definition), "definition_ref": self._publish(definition, created_at)}
            prepared = self.metadata.prepare_registration(tool)
            with self._database.transaction() as tx:
                if self.metadata.register(tx, prepared, evidence_ref=evidence, created_at=created_at) != tool:
                    raise StorageError("Skill tool version is bound to another exact definition")
                tx.commit()
            binding = ObservationBinding(canonical_bytes(tool), canonical_bytes(definition), _PROFILE,
                None, None, (), DirectoryObservation)
            bindings.append(binding)
            tools.append(tool)
        manifest = {"catalog_id": _OWNER, "version": _VERSION, "tools": tools}
        validate_harness("ToolCatalogManifest", manifest)
        snapshot: ToolCatalogSnapshot = {"catalog_id": _OWNER, "version": _VERSION,
            "catalog_digest": digest(manifest), "manifest_ref": self._publish(manifest, created_at)}
        validate_harness("ToolCatalogSnapshot", snapshot)
        return InstalledSkillTools((bindings[0], bindings[1]), canonical_bytes(snapshot))
