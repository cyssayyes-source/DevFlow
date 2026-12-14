"""Trusted initially disabled direct foreground process definition."""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
from typing import Any, cast

from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.native_source_digest import SOURCE_FORMAT, source_digest
from devflow.runtime.native_catalog import _NativeCatalogArtifacts, _object
from devflow.application.common.errors import StorageError
from devflow.runtime.ports.tools import ToolCatalogSnapshot, ToolDefinition, ToolRef
from devflow.runtime.processes import NativeProcessBinding
from devflow.tools.validation import canonical_bytes, digest, validate_harness


_OWNER = "devflow_native_process"
_VERSION = 11


def _schemas() -> tuple[dict[str, Any], dict[str, Any]]:
    text = {"type": "string", "minLength": 1, "maxLength": 128}
    sha256 = {"type": "string", "minLength": 64, "maxLength": 64}
    reference = _object({"artifact_id": text, "sha256": sha256,
        "size_bytes": {"type": "integer", "minimum": 0, "maximum": 1048576},
        "classification": {"type": "string", "maxLength": 14, "enum": ["restricted_raw"]},
        "projection_rule_version": {"type": "integer", "minimum": 1, "maximum": 9007199254740991},
        "source_artifact_id": text}, optional=("projection_rule_version", "source_artifact_id"))
    arguments = _object({"command": _object({"mode": {"type": "string", "maxLength": 6, "enum": ["direct"]},
        "executable": {"type": "string", "minLength": 1, "maxLength": 1024},
        "argv": {"type": "array", "maxItems": 128, "items": {"type": "string", "maxLength": 8192}}}),
        "cwd": {"type": "string", "minLength": 1, "maxLength": 1024},
        "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 60},
        "max_output_bytes": {"type": "integer", "minimum": 1, "maximum": 1048576}})
    output = _object({"data": _object({"exit_code": {"type": "integer"}, "tree_stopped": {"type": "boolean"},
        "writers_drained": {"type": "boolean"}, "disposed": {"type": "boolean"}, "stdout_ref": reference,
        "stderr_ref": reference, "spec_digest": sha256, "environment_digest": sha256}),
        "error_code": {"type": ["string", "null"], "minLength": 1, "maxLength": 128}})
    base = f"https://schemas.devflow.invalid/native-process/v{_VERSION}/execute_process"
    arguments["$id"], output["$id"] = base + "/input", base + "/output"
    return arguments, output


@dataclass(frozen=True, slots=True)
class InstalledProcessCatalog:
    binding: NativeProcessBinding
    _snapshot: bytes

    @property
    def snapshot(self) -> ToolCatalogSnapshot:
        return cast(ToolCatalogSnapshot, loads(self._snapshot))

    @property
    def tool(self) -> ToolRef:
        return cast(ToolRef, loads(self.binding.tool))


class NativeProcessCatalog(_NativeCatalogArtifacts):
    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore) -> None:
        super().__init__(database, store, owner_id=_OWNER)

    def install(self, *, created_at: str) -> InstalledProcessCatalog:
        evidence = self._publish({"kind": "native_process_installation", "version": _VERSION,
            "initial_availability": "disabled"}, created_at)
        arguments, output = _schemas()
        package = files("devflow")
        implementation = digest({"implementation": "devflow.native.process", "version": _VERSION,
            "source_format": SOURCE_FORMAT,
            "sources": {name: source_digest(package.joinpath(name).read_bytes()) for name in (
                "runtime/processes.py", "runtime/tools.py", "runtime/run_limits.py", "tools/process.py", "infrastructure/execution/windows.py")}})
        handler = f"devflow_native_execute_process_v{_VERSION}"
        definition: ToolDefinition = {"tool_id": "native.execute_process", "version": _VERSION,
            "origin": {"kind": "native", "handler_key": handler, "implementation_digest": implementation},
            "description_ref": self._publish({"description": "Execute an approved exact direct foreground process with bounded output and verified tree stop."}, created_at),
            "input_schema": self._schema(arguments, created_at), "output_schema": self._schema(output, created_at),
            "required_capabilities": ["process_execute"],
            "effect_profile_ref": self._publish({"scope": "controlled_local", "filesystem_isolation": False,
                "network_isolation": False, "side_effects": "non_replayable", "background": False}, created_at),
            "permission_profile_ref": self._publish({"permission_preset": "ask", "execution_policy": "approved-process-v1",
                "requires_consumed_approval": True, "environment": "minimal.v1", "shell": False}, created_at),
            "verifier_profile_ref": None,
            "recovery_class": "non_replayable", "execution_modes": ["controlled_local"], "cancellation": "cooperative",
            "limits": {"timeout_ms": 60000, "max_argument_bytes": 1048576, "max_result_bytes": 65536,
                "max_artifact_bytes": 1048576, "max_items": 128}}
        tool: ToolRef = {"tool_id": definition["tool_id"], "version": _VERSION,
            "definition_digest": digest(definition), "definition_ref": self._publish(definition, created_at)}
        prepared = self.metadata.prepare_registration(tool)
        with self._database.transaction() as tx:
            if self.metadata.register(tx, prepared, evidence_ref=evidence, created_at=created_at) != tool:
                raise StorageError("Native process version is bound to another exact reference")
            tx.commit()
        manifest = {"catalog_id": _OWNER, "version": _VERSION, "tools": [tool]}
        snapshot: ToolCatalogSnapshot = {"catalog_id": _OWNER, "version": _VERSION, "catalog_digest": digest(manifest),
            "manifest_ref": self._publish(manifest, created_at)}
        validate_harness("ToolCatalogSnapshot", snapshot)
        return InstalledProcessCatalog(NativeProcessBinding(canonical_bytes(tool), handler, implementation), canonical_bytes(snapshot))
