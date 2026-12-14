"""Independent initially-disabled definitions for trusted native observations."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
from typing import cast

from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.native_source_digest import SOURCE_FORMAT, source_digest
from devflow.runtime.native_catalog import _NativeCatalogArtifacts, _object
from devflow.runtime.observation_bindings import DirectoryObservation, ObservationBinding
from devflow.application.common.errors import StorageError
from devflow.runtime.ports.tools import ToolCatalogSnapshot, ToolDefinition, ToolRef
from devflow.tools.directory_search import directory_search_schemas
from devflow.tools.validation import canonical_bytes, digest, validate_harness


_OWNER = "devflow_native_observations"
_VERSION = 5
_PROFILE = "directory-depth-v1"


@dataclass(frozen=True, slots=True)
class InstalledObservationCatalog:
    bindings: tuple[ObservationBinding, ...]
    _snapshot: bytes

    @property
    def snapshot(self) -> ToolCatalogSnapshot:
        return cast(ToolCatalogSnapshot, loads(self._snapshot))

    @property
    def tools(self) -> dict[str, ToolRef]:
        return {binding.reference()["tool_id"]: binding.reference() for binding in self.bindings}


class NativeObservationCatalog(_NativeCatalogArtifacts):
    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore) -> None:
        super().__init__(database, store, owner_id=_OWNER)

    def install(self, *, created_at: str) -> InstalledObservationCatalog:
        evidence = self._publish({"kind": "native_observation_installation", "version": _VERSION,
            "initial_availability": "disabled"}, created_at)
        arguments, data = directory_search_schemas("list_directory")
        output = _object({"data": {**data, "type": ["object", "null"]},
            "error_code": {"type": ["string", "null"], "minLength": 1, "maxLength": 128}})
        # The tool proposal is unchanged. Only the runtime result envelope has
        # its own schema identity; nested $id must not redefine the data schema.
        output["properties"]["data"].pop("$id", None)
        output["$id"] = f"https://schemas.devflow.invalid/native-observation/v{_VERSION}/list_directory/output"
        package = files("devflow")
        sources = {name: source_digest(package.joinpath(name).read_bytes()) for name in (
            "runtime/tools.py", "runtime/run_limits.py", "runtime/observation_bindings.py", "runtime/observation_gateway.py",
            "tools/directory_search.py", "tools/directory-search-v1.json", "tools/readonly.py",
            "infrastructure/workspace/windows.py",
        )}
        policy = {"profile": _PROFILE, "scope_field": "path", "item_limit_field": "max_entries",
            "integer_fields": ["max_depth", "max_entries"], "max_depth": 64, "max_scan_entries": 10000,
            "ignore_policy": "trusted_access_guard_only", "hidden_files": "included", "case_sensitive": True}
        implementation = digest({"implementation": "devflow.native.observation", "version": _VERSION,
            "operation": "list_directory", "policy": policy, "output_envelope_version": 1,
            "source_format": SOURCE_FORMAT, "sources": sources})
        definition: ToolDefinition = {
            "tool_id": "native.list_directory", "version": _VERSION,
            "origin": {"kind": "native", "handler_key": f"devflow_observe_list_directory_v{_VERSION}",
                "implementation_digest": implementation},
            "description_ref": self._publish({"description": "List bounded directory entries with explicit depth, exclusion coverage and instance-bound cursors.",
                "policy": policy, "proposal_source_format": SOURCE_FORMAT,
                "proposal_sha256": source_digest(package.joinpath("tools/directory-search-v1.json").read_bytes())}, created_at),
            "input_schema": self._schema(arguments, created_at), "output_schema": self._schema(output, created_at),
            "required_capabilities": ["workspace_read"],
            "effect_profile_ref": self._publish({"kind": "read_only", "writes": False, "processes": False,
                "profile": _PROFILE}, created_at),
            "permission_profile_ref": self._publish({"permission_preset": "ask", "execution_policy": "readonly-v1",
                "requires_runtime_reservation": True, "path_guard": "deny_sensitive_v1", "profile": _PROFILE}, created_at),
            "recovery_class": "read_only", "verifier_profile_ref": None,
            "execution_modes": ["controlled_local"], "cancellation": "cooperative",
            "limits": {"timeout_ms": 30000, "max_argument_bytes": 16384, "max_result_bytes": 262144,
                "max_artifact_bytes": 1048576, "max_items": 1000},
        }
        tool: ToolRef = {"tool_id": definition["tool_id"], "version": _VERSION,
            "definition_digest": digest(definition), "definition_ref": self._publish(definition, created_at)}
        verified = self.metadata.prepare_registration(tool)
        with self._database.transaction() as tx:
            if self.metadata.register(tx, verified, evidence_ref=evidence, created_at=created_at) != tool:
                raise StorageError("Observation version is bound to another exact reference")
            tx.commit()
        binding = ObservationBinding(canonical_bytes(tool), canonical_bytes(definition), _PROFILE,
            "path", "max_entries", ("max_depth", "max_entries"), DirectoryObservation,
            argument_cursor="cursor", result_cursor="next_cursor")
        manifest = {"catalog_id": _OWNER, "version": _VERSION, "tools": [tool]}
        validate_harness("ToolCatalogManifest", manifest)
        snapshot: ToolCatalogSnapshot = {"catalog_id": _OWNER, "version": _VERSION,
            "catalog_digest": digest(manifest), "manifest_ref": self._publish(manifest, created_at)}
        validate_harness("ToolCatalogSnapshot", snapshot)
        return InstalledObservationCatalog((binding,), canonical_bytes(snapshot))
