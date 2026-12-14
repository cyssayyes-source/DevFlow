"""Trusted installation of immutable, initially disabled native read tools."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from importlib.resources import files
import sqlite3
from typing import Any, cast

from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import CatalogArtifactManagement
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.runtime.native_source_digest import SOURCE_FORMAT, source_digest
from devflow.application.common.errors import StorageError
from devflow.runtime.ports.tools import ArtifactRef, SchemaRef, ToolCatalogSnapshot, ToolDefinition, ToolRef
from devflow.runtime.tools import NativeReadBinding, ReadOperation
from devflow.tools.validation import canonical_bytes, digest, validate_harness


_OWNER = "devflow_native_readonly"
_VERSION = 14
_OPERATIONS: tuple[ReadOperation, ...] = ("list_files", "read_file", "search_text")
_DESCRIPTIONS = {
    "list_files": "List bounded workspace entries without following links; cursors expire on restart or inventory changes.",
    "read_file": "Read bounded decoded text lines and the observed original-byte hash.",
    "search_text": "Search literal text with bounded matches; regular expressions are not accepted.",
}


def _object(properties: dict[str, Any], *, optional: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False,
            "required": [name for name in properties if name not in optional], "properties": properties}


def _schemas(operation: ReadOperation) -> tuple[dict[str, Any], dict[str, Any]]:
    path = {"type": "string", "minLength": 1, "maxLength": 1024}
    sha256 = {"type": "string", "minLength": 64, "maxLength": 64}
    line = {"type": "integer", "minimum": 1, "maximum": 9007199254740991}
    if operation == "list_files":
        count = {"type": "integer", "minimum": 1, "maximum": 1000}
        cursor = {"type": "string", "minLength": 1, "maxLength": 2048}
        arguments = _object({"path": path, "recursive": {"type": "boolean"},
                             "max_entries": count, "cursor": cursor}, optional=("cursor",))
        data = _object({"entries": {"type": "array", "maxItems": 1000, "items": _object({
            "path": path, "kind": {"type": "string", "maxLength": 11,
                                   "enum": ["file", "directory", "link", "unsupported"]}})},
            "next_cursor": {**cursor, "type": ["string", "null"]}})
    elif operation == "read_file":
        arguments = _object({"path": path, "start_line": line,
                             "max_lines": {"type": "integer", "minimum": 1, "maximum": 2000},
                             "expected_sha256": sha256}, optional=("expected_sha256",))
        data = _object({"path": path, "start_line": line,
                        "lines": {"type": "array", "maxItems": 2000,
                                  "items": {"type": "string", "maxLength": 65536}},
                        "sha256": sha256, "encoding": {"type": "string", "maxLength": 9,
                            "enum": ["utf-8", "utf-8-sig", "utf-16-le", "utf-16-be"]}})
    else:
        arguments = _object({"path": path, "query": {"type": "string", "minLength": 1, "maxLength": 4096},
                             "case_sensitive": {"type": "boolean"},
                             "max_matches": {"type": "integer", "minimum": 1, "maximum": 500}})
        data = _object({"matches": {"type": "array", "maxItems": 500, "items": _object({
            "path": path, "line": line, "text": {"type": "string", "maxLength": 4096}, "sha256": sha256})}})
    output = _object({"data": {**data, "type": ["object", "null"]},
                      "error_code": {"type": ["string", "null"], "minLength": 1, "maxLength": 128}})
    base = f"https://schemas.devflow.invalid/native-readonly/v{_VERSION}/{operation}"
    arguments["$id"], output["$id"] = base + "/input", base + "/output"
    return arguments, output


def _implementation_digest(operation: ReadOperation) -> str:
    # Fixed package resources only: configuration cannot select imported code.
    package = files("devflow")
    sources = {name: source_digest(package.joinpath(name).read_bytes()) for name in (
        "runtime/tools.py", "runtime/run_limits.py", "tools/readonly.py", "infrastructure/workspace/windows.py",
    )}
    return digest({"implementation": "devflow.native.readonly", "version": _VERSION,
                   "operation": operation, "native_contract_version": 1, "output_envelope_version": 1,
                   "source_format": SOURCE_FORMAT, "sources": sources})


@dataclass(frozen=True, slots=True)
class InstalledNativeCatalog:
    """Immutable local bindings with copy-on-read public catalog references."""

    bindings: tuple[NativeReadBinding, ...]
    _snapshot: bytes

    @property
    def snapshot(self) -> ToolCatalogSnapshot:
        return cast(ToolCatalogSnapshot, loads(self._snapshot))

    @property
    def tools(self) -> dict[ReadOperation, ToolRef]:
        return {binding.operation: cast(ToolRef, loads(binding.tool)) for binding in self.bindings}


class _NativeCatalogArtifacts:
    """Shared immutable publication and reopen checks for trusted catalogs."""

    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore, *, owner_id: str) -> None:
        self._database = database
        self._owner_id = owner_id
        self._management = CatalogArtifactManagement(database, store, owner_id=owner_id)
        self.metadata: SqliteToolMetadata = self._management.metadata

    @staticmethod
    def _reference(row: sqlite3.Row) -> ArtifactRef:
        return {"artifact_id": row["id"], "sha256": row["content_hash"], "size_bytes": row["size"],
                "classification": "restricted_raw"}

    def _publish(self, value: Any, created_at: str) -> ArtifactRef:
        content = canonical_bytes(value)
        sha256 = hashlib.sha256(content).hexdigest()
        query = ("SELECT * FROM catalog_artifacts WHERE owner_id=? AND content_hash=? AND size=? "
                 "AND classification='restricted_raw' ORDER BY id LIMIT 1")
        parameters = (self._owner_id, sha256, len(content))
        row = self._database.read_one(query, parameters)
        if row is None:
            prepared = self._management.prepare(content)
            with self._database.transaction() as transaction:
                row = transaction.execute(query, parameters).fetchone()
                reference = (self._management.register(transaction, prepared, created_at=created_at)
                             if row is None else self._reference(row))
                transaction.commit()
        else:
            reference = self._reference(row)
        if self.metadata.read_artifact(reference, 1048576) != content:
            raise StorageError("Native catalog artifact differs from its trusted content")
        return reference

    def _schema(self, document: dict[str, Any], created_at: str) -> SchemaRef:
        reference = self._publish(document, created_at)
        return {"schema_id": document["$id"], "sha256": reference["sha256"], "document_ref": reference}


class NativeReadCatalog(_NativeCatalogArtifacts):
    """Composition-only management; installation never grants execution.

    The caller holds its data-directory lease. ToolRegistry receives only this
    manager's metadata reader and availability reader, never this writer.
    Availability changes remain explicit SqliteToolMetadata CAS operations.
    """

    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore) -> None:
        super().__init__(database, store, owner_id=_OWNER)

    def install(self, *, created_at: str) -> InstalledNativeCatalog:
        """Reopen exact versions or install them disabled; never replace a version."""
        evidence = self._publish({"kind": "native_catalog_installation", "version": _VERSION,
                                  "initial_availability": "disabled"}, created_at)
        effect = self._publish({"kind": "read_only", "writes": False, "processes": False}, created_at)
        permission = self._publish({"permission_preset": "ask", "execution_policy": "readonly-v1",
                                   "requires_runtime_reservation": True, "path_guard": "deny_sensitive_v1"}, created_at)
        tools: list[ToolRef] = []
        bindings: list[NativeReadBinding] = []
        for operation in _OPERATIONS:
            arguments, output = _schemas(operation)
            implementation = _implementation_digest(operation)
            handler_key = f"devflow_native_{operation}_v{_VERSION}"
            definition: ToolDefinition = {
                "tool_id": "native." + operation, "version": _VERSION,
                "origin": {"kind": "native", "handler_key": handler_key, "implementation_digest": implementation},
                "description_ref": self._publish({"description": _DESCRIPTIONS[operation]}, created_at),
                "input_schema": self._schema(arguments, created_at), "output_schema": self._schema(output, created_at),
                "required_capabilities": ["workspace_read"], "effect_profile_ref": effect,
                "permission_profile_ref": permission, "recovery_class": "read_only", "verifier_profile_ref": None,
                "execution_modes": ["controlled_local"], "cancellation": "cooperative",
                "limits": {"timeout_ms": 60000 if operation == "search_text" else 30000,
                           "max_argument_bytes": 16384, "max_result_bytes": 262144,
                           "max_artifact_bytes": 1048576,
                           "max_items": {"list_files": 1000, "read_file": 2000, "search_text": 500}[operation]},
            }
            tool: ToolRef = {"tool_id": definition["tool_id"], "version": _VERSION,
                             "definition_digest": digest(definition),
                             "definition_ref": self._publish(definition, created_at)}
            verified = self.metadata.prepare_registration(tool)
            with self._database.transaction() as transaction:
                registered = self.metadata.register(transaction, verified, evidence_ref=evidence, created_at=created_at)
                if registered != tool:
                    raise StorageError("Native tool version is bound to another exact reference")
                transaction.commit()
            tools.append(tool)
            bindings.append(NativeReadBinding(canonical_bytes(tool), operation, handler_key, implementation))
        manifest = {"catalog_id": _OWNER, "version": _VERSION, "tools": tools}
        validate_harness("ToolCatalogManifest", manifest)
        snapshot: ToolCatalogSnapshot = {"catalog_id": _OWNER, "version": _VERSION,
                                         "catalog_digest": digest(manifest),
                                         "manifest_ref": self._publish(manifest, created_at)}
        validate_harness("ToolCatalogSnapshot", snapshot)
        return InstalledNativeCatalog(tuple(bindings), canonical_bytes(snapshot))
