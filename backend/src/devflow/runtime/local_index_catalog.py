"""Independent, disabled index query definitions for original Gateway admission."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal, cast

from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.native_source_digest import GATEWAY_SOURCES, SOURCE_FORMAT, source_digest
from devflow.runtime.local_index_bindings import (
    IndexContextProvider, IndexOperation, LocalIndexBuildObservation, LocalIndexObservation,
)
from devflow.runtime.native_catalog import _NativeCatalogArtifacts, _object
from devflow.runtime.observation_bindings import ObservationBinding
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.tools.types import ToolCatalogSnapshot, ToolDefinition, ToolRef
from devflow.tools.index_queries import index_query_schema
from devflow.tools.validation import canonical_bytes, digest, validate_harness


_OWNER = "devflow_local_index"
_VERSION = 5
_OPERATIONS: tuple[IndexOperation, ...] = ("parse_symbols", "build_index", "semantic_search")
_PROFILE = {"parse_symbols": "local-symbols-v1", "semantic_search": "local-semantic-v1",
    "build_index": "local-index-build-v1"}
_SOURCE_MODULES = (
    "devflow.runtime.local_index_catalog", "devflow.runtime.local_index_bindings",
    "devflow.runtime.local_index_service", "devflow.runtime.observation_bindings",
    "devflow.runtime.local_index_management", "devflow.runtime.local_index_download",
    "devflow.runtime.local_index_runtime", "devflow.runtime.local_index_progress",
    "devflow.runtime.observation_gateway",
    *("devflow." + path.removesuffix(".py").replace("/", ".") for path in GATEWAY_SOURCES),
    "devflow.tools.index_queries", "devflow.tools.local_embeddings", "devflow.tools.semantic_index",
    "devflow.tools.symbol_index", "devflow.tools.local_worker", "devflow.tools.executor",
    "devflow.tools.native_types", "devflow.tools.validation", "devflow.tools.readonly",
    "devflow.infrastructure.workspace.windows", "devflow.infrastructure.artifacts.store",
    "devflow.infrastructure.sqlite.artifacts",
)


def _implementation_digest(operation: IndexOperation) -> str:
    # Names are fixed installed modules. No setting can choose imported code.
    sources: dict[str, str] = {}
    for name in _SOURCE_MODULES:
        location = import_module(name).__file__
        if location is None:
            raise StorageError("Index implementation source is unavailable")
        sources[name] = source_digest(Path(location).read_bytes())
    sources["tools/local-embedding-v1.json"] = source_digest(
        files("devflow.tools").joinpath("local-embedding-v1.json").read_bytes())
    return digest({"implementation": "devflow.local_index", "version": _VERSION,
        "operation": operation, "engine_operation": "get_symbols" if operation == "parse_symbols" else operation,
        "profile": _PROFILE[operation], "source_format": SOURCE_FORMAT, "sources": sources,
        "authority": "original_observation_reservation", "query_build": False, "query_download": False,
        "semantic_default": False, "result_envelope_version": 1})


def _output_schema(operation: IndexOperation) -> dict[str, Any]:
    path = {"type": "string", "minLength": 1, "maxLength": 1024}
    sha = {"type": "string", "minLength": 64, "maxLength": 64}
    line = {"type": "integer", "minimum": 1, "maximum": 10000000}
    count = {"type": "integer", "minimum": 0, "maximum": 10000000}
    if operation == "build_index":
        reference = _object({"artifact_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "sha256": sha, "size_bytes": {"type": "integer", "minimum": 0, "maximum": 16 * 1048576},
            "classification": {"type": "string", "maxLength": 14, "const": "restricted_raw"}})
        identity = _object({"run_id": {"type": "string", "minLength": 1, "maxLength": 256},
            "graph_thread_id": {"type": "string", "minLength": 1, "maxLength": 256},
            "execution_epoch": {"type": "integer", "minimum": 1, "maximum": 9007199254740991},
            "graph_version": {"type": "string", "minLength": 1, "maxLength": 256},
            "state_schema_version": {"type": "integer", "minimum": 1, "maximum": 9007199254740991}})
        data = _object({"index": _object({"identity": identity,
            "call_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "snapshot_ref": reference, "manifest_ref": reference,
            "revision": {"type": "string", "minLength": 1, "maxLength": 128}, "scope": path,
            "indexed_files": {"type": "integer", "minimum": 1, "maximum": 128},
            "configuration_revision": {"type": "integer", "minimum": 1, "maximum": 9007199254740991}})})
    elif operation == "parse_symbols":
        symbol = _object({"name": {"type": "string", "minLength": 1, "maxLength": 1024},
            "kind": {"type": "string", "maxLength": 8, "enum": ["class", "function", "method"]},
            "parents": {"type": "array", "maxItems": 32,
                "items": {"type": "string", "minLength": 1, "maxLength": 1024}},
            "start_line": line, "end_line": line})
        diagnostic = _object({"code": {"type": "string", "maxLength": 32,
                "enum": ["syntax_error", "unsupported_construct", "worker_limit"]},
            "start_line": line, "end_line": line})
        data = _object({"path": path, "sha256": sha,
            "profile": _object({"parser_sha256": sha, "grammar_sha256": sha,
                "query_sha256": sha, "language": {"type": "string", "maxLength": 6, "const": "python"}}),
            "symbols": {"type": "array", "maxItems": 1000, "items": symbol},
            "diagnostics": {"type": "array", "maxItems": 100, "items": diagnostic},
            "complete": {"type": "boolean"}})
    else:
        coverage = _object({"scope": path, "manifest_sha256": sha, "indexed_files": count,
            "excluded_files": count, "failed_files": count, "complete": {"type": "boolean"},
            "candidates": {"type": "integer", "minimum": 0, "maximum": 100},
            "stale_hits": count, "denied_hits": count, "unreadable_hits": count, "limited_hits": count})
        match = _object({"path": path, "sha256": sha, "start_line": line, "end_line": line,
            "score": {"type": "number", "minimum": -1, "maximum": 1},
            "text": {"type": "string", "maxLength": 16384}})
        data = _object({"matches": {"type": "array", "maxItems": 100, "items": match},
            "index_revision": {"type": "string", "minLength": 1, "maxLength": 128},
            "profile": _object({"index_sha256": sha, "embedding_sha256": sha,
                "chunk_sha256": sha, "metric": {"type": "string", "maxLength": 17, "const": "cosine_similarity"}}),
            "coverage": coverage})
    output = _object({"data": {**data, "type": ["object", "null"]},
        "error_code": {"type": ["string", "null"], "minLength": 1, "maxLength": 128}})
    output["$id"] = f"https://schemas.devflow.invalid/local-index/v1/{operation}/output"
    return output


@dataclass(frozen=True, slots=True)
class InstalledLocalIndexCatalog:
    bindings: tuple[ObservationBinding, ...]
    _snapshot: bytes

    @property
    def snapshot(self) -> ToolCatalogSnapshot:
        return cast(ToolCatalogSnapshot, loads(self._snapshot))

    @property
    def tools(self) -> dict[str, ToolRef]:
        return {item.reference()["tool_id"].removeprefix("native."): item.reference() for item in self.bindings}


class LocalIndexCatalog(_NativeCatalogArtifacts):
    """Publish immutable exact tools disabled; installation grants no execution."""

    def __init__(self, database: SqliteDatabase, store: LocalArtifactStore) -> None:
        super().__init__(database, store, owner_id=_OWNER)

    def install(self, context: IndexContextProvider, *, created_at: str) -> InstalledLocalIndexCatalog:
        if not callable(context):
            raise TypeError("The original per-call trusted index context provider is required")
        evidence = self._publish({"kind": "local_index_installation", "version": _VERSION,
            "initial_availability": "disabled", "semantic_default": False}, created_at)
        bindings: list[ObservationBinding] = []
        for operation in _OPERATIONS:
            if operation == "build_index":
                engine_operation = "build"
                scope, limit = "scope", "max_files"
                arguments = _object({"scope": {"type": "string", "minLength": 1, "maxLength": 1024},
                    "paths": {"type": "array", "minItems": 1, "maxItems": 128,
                        "items": {"type": "string", "minLength": 1, "maxLength": 1024}},
                    "max_files": {"type": "integer", "minimum": 1, "maximum": 128}})
            else:
                query_operation: Literal["get_symbols", "semantic_search"] = (
                    "get_symbols" if operation == "parse_symbols" else "semantic_search")
                engine_operation = query_operation
                scope, limit = ("path", "max_symbols") if operation == "parse_symbols" else ("scope", "top_k")
                arguments = index_query_schema(query_operation)
            arguments["$id"] = f"https://schemas.devflow.invalid/local-index/v1/{operation}/input"
            policy = {"profile": _PROFILE[operation], "engine_operation": engine_operation,
                "source_bytes": "original_workspace_observation", "ignore_policy": "trusted_access_guard_only",
                "runtime": "original_async_executor_task", "query_build": False, "query_download": False,
                "semantic_default": False, "semantic_record": "original_committed_adopted_build_receipt"}
            definition: ToolDefinition = {
                "tool_id": "native." + operation, "version": _VERSION,
                "origin": {"kind": "native", "handler_key": f"devflow_local_index_{operation}_v1",
                    "implementation_digest": _implementation_digest(operation)},
                "description_ref": self._publish({"description": (
                    "Parse bounded Python symbols from the authorized original workspace file using the pinned local parser."
                    if operation == "parse_symbols" else
                    "Build a bounded local semantic cache for explicitly selected authorized paths through the original reserved job."
                    if operation == "build_index" else
                    "Search a previously committed local semantic index and verify returned source hashes; never build or download."),
                    "policy": policy}, created_at),
                "input_schema": self._schema(arguments, created_at),
                "output_schema": self._schema(_output_schema(operation), created_at),
                "required_capabilities": ["workspace_read"],
                "effect_profile_ref": self._publish({"kind": "read_only", "writes": False,
                    "processes": "bounded_local_inference_only", "profile": _PROFILE[operation]}, created_at),
                "permission_profile_ref": self._publish({"permission_preset": "ask",
                    "execution_policy": "readonly-v1", "requires_runtime_reservation": True,
                    "path_guard": "deny_sensitive_v1", "profile": _PROFILE[operation]}, created_at),
                "recovery_class": "read_only", "verifier_profile_ref": None,
                "execution_modes": ["controlled_local"], "cancellation": "cooperative",
                "limits": {"timeout_ms": 180000 if operation == "build_index" else 60000, "max_argument_bytes": 16384,
                    "max_result_bytes": 262144,
                    "max_artifact_bytes": 16 * 1048576 if operation == "build_index" else 1048576,
                    "max_items": {"parse_symbols": 1000, "build_index": 128, "semantic_search": 100}[operation]},
            }
            tool: ToolRef = {"tool_id": definition["tool_id"], "version": _VERSION,
                "definition_digest": digest(definition), "definition_ref": self._publish(definition, created_at)}
            prepared = self.metadata.prepare_registration(tool)
            with self._database.transaction() as tx:
                if self.metadata.register(tx, prepared, evidence_ref=evidence, created_at=created_at) != tool:
                    raise StorageError("Local index tool version is bound to another exact reference")
                tx.commit()

            def factory(selected: IndexOperation = operation) -> LocalIndexObservation | LocalIndexBuildObservation:
                return (LocalIndexBuildObservation() if selected == "build_index"
                    else LocalIndexObservation(selected, context))

            def factory_for(identity: GraphIdentity, selected: IndexOperation = operation) -> LocalIndexObservation | LocalIndexBuildObservation:
                return (LocalIndexBuildObservation() if selected == "build_index"
                    else LocalIndexObservation(selected, context, identity=identity))

            bindings.append(ObservationBinding(canonical_bytes(tool), canonical_bytes(definition),
                _PROFILE[operation], scope, limit, (limit,), factory,
                async_dispatch=True, factory_for=factory_for))
        manifest = {"catalog_id": _OWNER, "version": _VERSION, "tools": [item.reference() for item in bindings]}
        validate_harness("ToolCatalogManifest", manifest)
        snapshot: ToolCatalogSnapshot = {"catalog_id": _OWNER, "version": _VERSION,
            "catalog_digest": digest(manifest), "manifest_ref": self._publish(manifest, created_at)}
        validate_harness("ToolCatalogSnapshot", snapshot)
        return InstalledLocalIndexCatalog(tuple(bindings), canonical_bytes(snapshot))
