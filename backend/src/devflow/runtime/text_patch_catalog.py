"""Exact named text-write definitions over the existing approved file journal."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
from typing import cast

from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.native_source_digest import SOURCE_FORMAT, source_digest
from devflow.runtime.native_catalog import _NativeCatalogArtifacts
from devflow.runtime.native_patch_catalog import _schemas
from devflow.runtime.patches import NativePatchBinding
from devflow.application.common.errors import StorageError
from devflow.runtime.ports.tools import ToolCatalogSnapshot, ToolDefinition, ToolRef
from devflow.tools.text_write import TextWriteOperation, text_write_schema
from devflow.tools.validation import canonical_bytes, digest, validate_harness


_OWNER = "devflow_native_text_patch"
_VERSION = 4
_PROFILE = "exact-text-images-v1"
_OPERATIONS: tuple[TextWriteOperation, ...] = ("write_file", "edit_file")


@dataclass(frozen=True, slots=True)
class InstalledTextPatchCatalog:
    bindings: tuple[NativePatchBinding, ...]
    _snapshot: bytes

    @property
    def snapshot(self) -> ToolCatalogSnapshot:
        return cast(ToolCatalogSnapshot, loads(self._snapshot))

    @property
    def tools(self) -> dict[TextWriteOperation, ToolRef]:
        return {cast(TextWriteOperation, binding.operation): cast(ToolRef, loads(binding.tool)) for binding in self.bindings}


class NativeTextPatchCatalog(_NativeCatalogArtifacts):
    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore) -> None:
        super().__init__(database, store, owner_id=_OWNER)

    def install(self, *, created_at: str) -> InstalledTextPatchCatalog:
        evidence = self._publish({"kind": "native_text_patch_installation", "version": _VERSION,
            "initial_availability": "disabled"}, created_at)
        package = files("devflow")
        sources = {name: source_digest(package.joinpath(name).read_bytes()) for name in (
            "runtime/tools.py", "runtime/patches.py", "runtime/run_limits.py", "tools/patch.py", "tools/text_write.py",
            "infrastructure/workspace/windows.py",
        )}
        bindings = []
        tools = []
        for operation in _OPERATIONS:
            arguments, output = text_write_schema(operation), _schemas()[1]
            output["$id"] = f"https://schemas.devflow.invalid/native-text-patch/v{_VERSION}/{operation}/output"
            policy = {"profile": _PROFILE, "operation": operation, "input_version": 1,
                "max_files": 1, "max_file_bytes": 1048576, "max_total_image_bytes": 2097152,
                "default_expected_matches": 1, "fuzzy_matching": False, "preserve_existing_encoding": True,
                "preserve_existing_newline": True, "unknown_replay": "forbidden"}
            implementation = digest({"implementation": "devflow.native.text_patch", "version": _VERSION,
                "policy": policy, "source_format": SOURCE_FORMAT, "sources": sources})
            handler = f"devflow_native_{operation}_v{_VERSION}"
            definition: ToolDefinition = {"tool_id": "native." + operation, "version": _VERSION,
                "origin": {"kind": "native", "handler_key": handler, "implementation_digest": implementation},
                "description_ref": self._publish({"description": (
                    "Create or replace one exact text file after consumed approval with fixed before and after images."
                    if operation == "write_file" else
                    "Edit exact text matches in one file after consumed approval, preserving original encoding and newlines."),
                    "policy": policy}, created_at),
                "input_schema": self._schema(arguments, created_at), "output_schema": self._schema(output, created_at),
                "required_capabilities": ["workspace_read", "workspace_write"],
                "effect_profile_ref": self._publish({"profile": _PROFILE, "writes": True, "processes": False,
                    "network": False, "scope": "approved_paths", "rollback": "unsupported"}, created_at),
                "permission_profile_ref": self._publish({"profile": _PROFILE, "permission_preset": "ask",
                    "execution_policies": ["approved-patch-v1", "approved-process-v1"],
                    "requires_runtime_reservation": True, "requires_consumed_approval": True,
                    "before_image_read": "exact_approved_path", "path_guard": "deny_sensitive_v1"}, created_at),
                "recovery_class": "verifiable_write",
                "verifier_profile_ref": self._publish({"profile": "exact_file_image_v1",
                    "requires_before_image": True, "requires_path_identity": True,
                    "requires_post_write_observation": True, "unknown_replay": "forbidden"}, created_at),
                "execution_modes": ["controlled_local"], "cancellation": "cooperative",
                "limits": {"timeout_ms": 60000, "max_argument_bytes": 1048576,
                    "max_result_bytes": 262144, "max_artifact_bytes": 1048576, "max_items": 1}}
            tool: ToolRef = {"tool_id": definition["tool_id"], "version": _VERSION,
                "definition_digest": digest(definition), "definition_ref": self._publish(definition, created_at)}
            verified = self.metadata.prepare_registration(tool)
            with self._database.transaction() as tx:
                if self.metadata.register(tx, verified, evidence_ref=evidence, created_at=created_at) != tool:
                    raise StorageError("Text patch version is bound to another exact reference")
                tx.commit()
            tools.append(tool)
            bindings.append(NativePatchBinding(canonical_bytes(tool), handler, implementation, operation))
        manifest = {"catalog_id": _OWNER, "version": _VERSION, "tools": tools}
        validate_harness("ToolCatalogManifest", manifest)
        snapshot: ToolCatalogSnapshot = {"catalog_id": _OWNER, "version": _VERSION,
            "catalog_digest": digest(manifest), "manifest_ref": self._publish(manifest, created_at)}
        validate_harness("ToolCatalogSnapshot", snapshot)
        return InstalledTextPatchCatalog(tuple(bindings), canonical_bytes(snapshot))
