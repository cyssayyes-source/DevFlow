"""Trusted, initially disabled patch definition over the common catalog store."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
from typing import Any, cast

from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.native_source_digest import SOURCE_FORMAT, source_digest
from devflow.runtime.native_catalog import _NativeCatalogArtifacts, _object
from devflow.runtime.patches import NativePatchBinding
from devflow.application.common.errors import StorageError
from devflow.runtime.ports.tools import ToolCatalogSnapshot, ToolDefinition, ToolRef
from devflow.tools.validation import canonical_bytes, digest, validate_harness


_OWNER = "devflow_native_patch"
_VERSION = 12


def _schemas() -> tuple[dict[str, Any], dict[str, Any]]:
    path = {"type": "string", "minLength": 1, "maxLength": 1024}
    identifier = {"type": "string", "minLength": 1, "maxLength": 128}
    sha256 = {"type": ["string", "null"], "minLength": 64, "maxLength": 64}
    operation = _object({"path": path,
        "operation": {"type": "string", "maxLength": 6, "enum": ["create", "modify", "delete"]},
        "before": _object({"exists": {"type": "boolean"}, "sha256": sha256}),
        "patch": {"type": "string", "minLength": 1, "maxLength": 65536}}, optional=("patch",))
    arguments = _object({"operations": {"type": "array", "minItems": 1, "maxItems": 100, "items": operation}})
    file = _object({"id": identifier, "path": path,
        "status": {"type": "string", "maxLength": 11, "enum": ["applied", "failed", "not_applied", "unknown"]},
        "evidence_ref": identifier, "error_code": {"type": ["string", "null"], "minLength": 1, "maxLength": 128}})
    data = _object({"change_set_id": identifier,
        "status": {"type": "string", "maxLength": 7, "enum": ["applied", "partial", "failed", "unknown"]},
        "files": {"type": "array", "minItems": 1, "maxItems": 100, "items": file}})
    output = _object({"data": data, "error_code": {"type": ["string", "null"], "minLength": 1, "maxLength": 128}})
    base = f"https://schemas.devflow.invalid/native-patch/v{_VERSION}/apply_patch"
    arguments["$id"], output["$id"] = base + "/input", base + "/output"
    return arguments, output


def _implementation_digest() -> str:
    package = files("devflow")
    sources = {name: source_digest(package.joinpath(name).read_bytes()) for name in (
        "runtime/tools.py", "runtime/patches.py", "runtime/run_limits.py", "tools/patch.py", "infrastructure/workspace/windows.py",
    )}
    return digest({"implementation": "devflow.native.patch", "version": _VERSION,
                   "native_contract_version": 1, "output_envelope_version": 1,
                   "source_format": SOURCE_FORMAT, "sources": sources})


@dataclass(frozen=True, slots=True)
class InstalledPatchCatalog:
    binding: NativePatchBinding
    _snapshot: bytes

    @property
    def snapshot(self) -> ToolCatalogSnapshot:
        return cast(ToolCatalogSnapshot, loads(self._snapshot))

    @property
    def tool(self) -> ToolRef:
        return cast(ToolRef, loads(self.binding.tool))


class NativePatchCatalog(_NativeCatalogArtifacts):
    """Installing a definition grants neither availability nor write permission."""

    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore) -> None:
        super().__init__(database, store, owner_id=_OWNER)

    def install(self, *, created_at: str) -> InstalledPatchCatalog:
        evidence = self._publish({"kind": "native_patch_installation", "version": _VERSION,
                                  "initial_availability": "disabled"}, created_at)
        arguments, output = _schemas()
        implementation = _implementation_digest()
        handler_key = f"devflow_native_apply_patch_v{_VERSION}"
        definition: ToolDefinition = {
            "tool_id": "native.apply_patch", "version": _VERSION,
            "origin": {"kind": "native", "handler_key": handler_key, "implementation_digest": implementation},
            "description_ref": self._publish({"description": "Apply an approved bounded patch to exact workspace files with durable per-file evidence."}, created_at),
            "input_schema": self._schema(arguments, created_at), "output_schema": self._schema(output, created_at),
            "required_capabilities": ["workspace_read", "workspace_write"],
            "effect_profile_ref": self._publish({"writes": True, "processes": False, "network": False,
                "scope": "approved_paths", "rollback": "unsupported"}, created_at),
            "permission_profile_ref": self._publish({"permission_preset": "ask", "execution_policies": ["approved-patch-v1", "approved-process-v1"],
                "requires_runtime_reservation": True, "requires_consumed_approval": True,
                "path_guard": "deny_sensitive_v1"}, created_at),
            "recovery_class": "verifiable_write",
            "verifier_profile_ref": self._publish({"profile": "exact_file_image_v1",
                "requires_before_image": True, "requires_path_identity": True, "requires_post_write_observation": True,
                "unknown_replay": "forbidden"}, created_at),
            "execution_modes": ["controlled_local"], "cancellation": "cooperative",
            "limits": {"timeout_ms": 60000, "max_argument_bytes": 1048576, "max_result_bytes": 262144,
                       "max_artifact_bytes": 1048576, "max_items": 100},
        }
        tool: ToolRef = {"tool_id": definition["tool_id"], "version": _VERSION,
                         "definition_digest": digest(definition), "definition_ref": self._publish(definition, created_at)}
        verified = self.metadata.prepare_registration(tool)
        with self._database.transaction() as tx:
            if self.metadata.register(tx, verified, evidence_ref=evidence, created_at=created_at) != tool:
                raise StorageError("Native patch version is bound to another exact reference")
            tx.commit()
        manifest = {"catalog_id": _OWNER, "version": _VERSION, "tools": [tool]}
        validate_harness("ToolCatalogManifest", manifest)
        snapshot: ToolCatalogSnapshot = {"catalog_id": _OWNER, "version": _VERSION,
            "catalog_digest": digest(manifest), "manifest_ref": self._publish(manifest, created_at)}
        validate_harness("ToolCatalogSnapshot", snapshot)
        return InstalledPatchCatalog(NativePatchBinding(canonical_bytes(tool), handler_key, implementation), canonical_bytes(snapshot))
