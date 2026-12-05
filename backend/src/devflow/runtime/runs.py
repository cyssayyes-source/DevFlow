"""Atomic Run creation from trusted, immutable configuration observations."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import sqlite3
from typing import Any, cast
from uuid import uuid4

from contracts.tools_v2 import validate_tool_fact
from contracts.validation import loads, validate, validate_run_invariants
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.database import _canonical_json
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.runtime.ports.credentials import ProviderBinding
from devflow.runtime.ports.storage import StorageError
from devflow.runtime.ports.tools import ToolCatalogSnapshot, ToolDefinition, ToolRef
from devflow.tools.registry import ToolRegistry
from devflow.workspaces.service import WorkspaceRoot


_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
_MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024


class RunCreationError(StorageError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _encode(value: Any) -> str:
    result = _canonical_json(value)
    if len(result.encode("utf-8")) > _MAX_SNAPSHOT_BYTES:
        raise RunCreationError("RUN_SNAPSHOT_TOO_LARGE")
    return result


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class PreparedRun:
    """In-process proof issued after trusted preflight, never accepted from HTTP."""

    session_id: str
    request: str
    binding: ProviderBinding
    configuration: str
    _issuer: object = field(repr=False, compare=False)


def run_projection(row: sqlite3.Row, configuration: dict[str, Any]) -> dict[str, Any]:
    """Project current facts; old incomplete records are never default-authorized."""
    keys = set(row.keys())
    result = {key: row[key] for key in (
        "id", "session_id", "workspace_id", "status", "version", "pause_status",
        "pause_generation", "received_input_seq", "applied_input_seq", "context_revision",
        "last_event_seq", "created_at", "started_at", "finished_at", "cancel_requested_at",
    )}
    result.update(
        execution_mode=configuration["execution_mode"],
        provider_id=configuration["model"]["provider_id"],
        model_id=configuration["model"]["model_id"],
        api_profile=configuration["model"]["api_profile"],
        blocking_approval_id=row["blocking_approval_id"] if "blocking_approval_id" in keys else None,
        blocking_question_id=row["blocking_question_id"] if "blocking_question_id" in keys else None,
        validation_status=row["validation_status"] if "validation_status" in keys else "not_run",
        retry_of_run_id=row["retry_of_run_id"] if "retry_of_run_id" in keys else None,
    )
    for key in ("result_message_id", "pause_requested_at", "paused_at", "error_code", "error_summary", "recovery_reason"):
        if key in keys and row[key] is not None:
            result[key] = row[key]
    validate_run_invariants(result, version=2)
    return result


class RunService:
    """Prepare external facts outside a transaction, then recheck stored facts.

    Creation fixes reviewed capabilities under the ``ask`` policy. It does not
    acquire a claim, dispatch a graph or authorize a tool/model operation.
    """

    def __init__(
        self, database: SqliteDatabase, metadata: SqliteToolMetadata, *,
        observe_root: Callable[[str], WorkspaceRoot],
        patch_tools: tuple[ToolRef, ...] = (),
        process_tools: tuple[ToolRef, ...] = (),
    ) -> None:
        self._database, self._metadata, self._observe_root = database, metadata, observe_root
        self._messages = MessageRepository(database)
        self._issuer = object()
        for tool in (*patch_tools, *process_tools):
            validate_tool_fact("ToolRef", tool)
        self._patch_tools = frozenset(_encode(tool) for tool in patch_tools)
        if len(self._patch_tools) != len(patch_tools) or len(patch_tools) > 128:
            raise ValueError("Duplicate or excessive reviewed patch bindings")
        self._process_tools = frozenset(_encode(tool) for tool in process_tools)
        if (len(self._process_tools) != len(process_tools) or len(process_tools) > 128
                or self._process_tools & self._patch_tools):
            raise ValueError("Duplicate, conflicting or excessive reviewed process bindings")

    def _supports_tool(self, tool: ToolRef, definition: ToolDefinition) -> bool:
        if definition["recovery_class"] == "read_only":
            return True
        patch = (_encode(tool) in self._patch_tools
                and definition["recovery_class"] == "verifiable_write"
                and definition["origin"]["kind"] == "native"
                and definition["cancellation"] == "cooperative"
                and "workspace_write" in definition["required_capabilities"])
        process = (_encode(tool) in self._process_tools
                   and definition["recovery_class"] == "non_replayable"
                   and definition["origin"]["kind"] == "native"
                   and definition["cancellation"] == "cooperative"
                   and "process_execute" in definition["required_capabilities"])
        return patch or process

    def prepare(
        self, session_id: str, request: dict[str, Any], *, binding: ProviderBinding,
        catalog: ToolCatalogSnapshot, graph_version: str, state_schema_version: int,
        capabilities: frozenset[str], permission_preset: str = "ask",
    ) -> PreparedRun:
        validate("common.schema.json", session_id, "Id", version=2)
        validate("api.schema.json", request, "CreateRunRequest", version=2)
        request_json = _encode(request)
        request = loads(request_json)
        if permission_preset != "ask":
            raise RunCreationError("PERMISSION_PRESET_UNSUPPORTED")
        if request["execution_mode"] != "controlled_local":
            raise RunCreationError("EXECUTION_CAPABILITY_UNAVAILABLE")
        if not isinstance(binding, ProviderBinding):
            raise RunCreationError("PROVIDER_BINDING_REQUIRED")
        if (request["model"]["provider_id"] != binding.provider_id
                or request["model"]["api_profile"] != binding.api_profile
                or request["model"].get("configuration_ref", binding.config_id) != binding.config_id):
            raise RunCreationError("PROVIDER_BINDING_MISMATCH")
        validate("common.schema.json", graph_version, "Id", version=2)
        validate("common.schema.json", state_schema_version, "Version", version=2)
        if not isinstance(capabilities, frozenset) or any(
            not isinstance(value, str) or not value or len(value) > 128 for value in capabilities
        ):
            raise RunCreationError("EXECUTION_CAPABILITY_UNAVAILABLE")
        with self._database.snapshot() as connection:
            workspace = connection.execute(
                """SELECT w.*, s.archived_at FROM sessions AS s JOIN workspaces AS w
                   ON w.id=s.workspace_id WHERE s.id=?""", (session_id,),
            ).fetchone()
        if workspace is None or workspace["archived_at"] is not None:
            raise RunCreationError("SESSION_NOT_AVAILABLE")
        observed = self._observe_root(workspace["canonical_root"])
        if (not isinstance(observed, WorkspaceRoot) or observed.identity_key != workspace["root_identity"]
                or observed.canonical_root != workspace["canonical_root"]):
            raise RunCreationError("WORKSPACE_IDENTITY_CHANGED")
        validate_tool_fact("ToolCatalogSnapshot", catalog)
        catalog = cast(ToolCatalogSnapshot, loads(_encode(catalog)))
        manifest = loads(self._metadata.read_artifact(catalog["manifest_ref"], 1048576))
        validate_tool_fact("ToolCatalogManifest", manifest)
        if (manifest["catalog_id"] != catalog["catalog_id"] or manifest["version"] != catalog["version"]
                or _hash(_encode(manifest)) != catalog["catalog_digest"]):
            raise RunCreationError("TOOL_CATALOG_MISMATCH")
        registry = ToolRegistry(self._metadata.read_artifact, self._metadata.availability)
        tools: list[dict[str, Any]] = []
        for tool in manifest["tools"]:
            registry.register(tool)
            definition = registry.resolve(catalog, tool)
            availability = registry.availability(tool)
            if (availability["status"] != "enabled" or not self._supports_tool(tool, definition)
                    or "controlled_local" not in definition["execution_modes"]
                    or not set(definition["required_capabilities"]).issubset(capabilities)):
                raise RunCreationError("EXECUTION_CAPABILITY_UNAVAILABLE")
            tools.append({"tool": tool, "availability_revision": availability["revision"]})
        with self._database.snapshot() as connection:
            artifact = connection.execute("SELECT owner_id FROM catalog_artifacts WHERE id=?",
                                          (catalog["manifest_ref"]["artifact_id"],)).fetchone()
        if artifact is None:
            raise RunCreationError("TOOL_CATALOG_NOT_REGISTERED")
        configuration = {
            "schema_version": 1, "workspace_id": workspace["id"],
            "canonical_root": observed.canonical_root, "root_identity": observed.identity_key,
            "graph_version": graph_version, "state_schema_version": state_schema_version,
            "execution_mode": "controlled_local", "permission_preset": "ask",
            "provider_binding": asdict(binding), "model": request["model"],
            "catalog": catalog, "catalog_owner_id": artifact["owner_id"], "tools": tools,
            "capabilities": sorted(capabilities), "budget": request["budget"],
        }
        approved_patch_tools = [entry["tool"] for entry in tools if _encode(entry["tool"]) in self._patch_tools]
        if approved_patch_tools:
            configuration["patch_tools"] = approved_patch_tools
        approved_process_tools = [entry["tool"] for entry in tools if _encode(entry["tool"]) in self._process_tools]
        if approved_process_tools:
            configuration["process_tools"] = approved_process_tools
        return PreparedRun(session_id, request_json, binding, _encode(configuration), self._issuer)

    def create(
        self, session_id: str, request: dict[str, Any], *, idempotency_key: str,
        prepared: PreparedRun | None = None,
    ) -> dict[str, Any]:
        validate("common.schema.json", session_id, "Id", version=2)
        validate("api.schema.json", request, "CreateRunRequest", version=2)
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128:
            raise RunCreationError("IDEMPOTENCY_KEY_REQUIRED")
        encoded_request = _encode(request)
        request = loads(encoded_request)
        scope = "create_run:" + session_id
        with self._database.transaction() as tx:
            receipt = tx.find_receipt(scope, idempotency_key, request)
            if receipt is not None:
                return cast(dict[str, Any], receipt.response_body)
            if (not isinstance(prepared, PreparedRun) or prepared._issuer is not self._issuer
                    or prepared.session_id != session_id or prepared.request != encoded_request):
                raise RunCreationError("RUN_PREFLIGHT_REQUIRED")
            configuration = loads(prepared.configuration)
            self._recheck(tx, session_id, configuration, prepared.binding)
            if tx.execute("SELECT 1 FROM runs WHERE session_id=? AND status NOT IN ('succeeded','failed','cancelled')",
                          (session_id,)).fetchone() is not None:
                raise RunCreationError("SESSION_HAS_ACTIVE_RUN")
            sources = self._sources(tx, session_id, request.get("source_message_ids", []))
            now = datetime.now(timezone.utc)
            try:
                deadline = now + timedelta(seconds=request["budget"]["deadline_seconds"])
            except OverflowError:
                raise RunCreationError("BUDGET_LIMIT_UNSUPPORTED") from None
            created_at, deadline_at = now.isoformat().replace("+00:00", "Z"), deadline.isoformat().replace("+00:00", "Z")
            run_id, message_id = "run_" + uuid4().hex, "message_" + uuid4().hex
            configuration.update(run_id=run_id, deadline_at=deadline_at)
            policy = {
                "schema_version": 1, "run_id": run_id, "workspace_id": configuration["workspace_id"],
                "root_identity": configuration["root_identity"], "canonical_root": configuration["canonical_root"],
                "preset": "ask", "rule_version": ("approved-process-v1" if configuration.get("process_tools")
                    else "approved-patch-v1" if configuration.get("patch_tools") else "readonly-v1"),
                "execution_mode": "controlled_local",
                "catalog": configuration["catalog"], "tools": configuration["tools"],
                "capabilities": configuration["capabilities"],
                "network": "unrestricted_local" if configuration.get("process_tools") else "none",
                "environment": "minimal.v1" if configuration.get("process_tools") else "none",
                "sensitive_files": "file_tools_denied_process_unisolated" if configuration.get("process_tools") else "denied",
                "side_effects": "approval_required" if configuration.get("patch_tools") or configuration.get("process_tools") else "unavailable",
                "budget": configuration["budget"],
            }
            configuration["execution_policy"] = policy
            configuration["execution_policy_digest"] = _hash(_encode(policy))
            config_json = _encode(configuration)
            tx.execute("""INSERT INTO runs (id, session_id, workspace_id, status, graph_thread_id, created_at)
                          VALUES (?, ?, ?, 'queued', ?, ?)""",
                       (run_id, session_id, configuration["workspace_id"], "devflow:run:" + run_id, created_at))
            tx.execute("INSERT INTO run_configurations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                run_id, prepared.binding.config_id, prepared.binding.config_version, prepared.binding.provider_id,
                request["model"]["model_id"], prepared.binding.api_profile, configuration["graph_version"],
                configuration["state_schema_version"], "controlled_local", "ask", configuration["execution_policy_digest"],
                configuration["catalog_owner_id"], configuration["catalog"]["manifest_ref"]["artifact_id"],
                config_json, _hash(config_json), _encode(request["budget"]), deadline_at,
            ))
            tx.append_events({"run_id": run_id, "expected_run_version": 1, "transaction_id": tx.transaction_id,
                              "events": [{"schema_version": 2, "type": "run.created", "run_id": run_id,
                                          "seq": 1, "run_version": 1, "occurred_at": created_at,
                                          "payload": {"session_id": session_id, "workspace_id": configuration["workspace_id"],
                                                      "status": "queued", "execution_mode": "controlled_local",
                                                      "provider_id": prepared.binding.provider_id,
                                                      "model_id": request["model"]["model_id"], "api_profile": prepared.binding.api_profile}}]})
            message = self._messages.create(tx, {
                "id": message_id, "session_id": session_id, "run_id": run_id, "role": "user",
                "status": "final", "version": 1, "content": request["text"], "content_offset": len(request["text"]),
                "content_hash": _hash(request["text"]), "created_at": created_at,
                "source_model_step_id": None, "source_attempt_id": None, "source_input_entry_id": None,
                "based_input_seq": 0, "context_revision": 0, "usage_class": "process", "superseded_reason": None,
            })
            input_json = _encode({"schema_version": 1, "run_id": run_id, "trigger_message": message,
                                  "source_messages": sources, "selection_version": "explicit-current-v1",
                                  "config_hash": _hash(config_json)})
            tx.execute("INSERT INTO run_inputs VALUES (?, ?, ?, ?, ?)",
                       (run_id, message_id, _encode(request.get("source_message_ids", [])), input_json, _hash(input_json)))
            for ordinal, source in enumerate(sources):
                tx.execute("INSERT INTO run_source_messages VALUES (?, ?, ?, ?)",
                           (run_id, ordinal, source["id"], source["version"]))
            row = tx.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            result = run_projection(row, configuration)
            tx.store_receipt(scope, idempotency_key, request, 201, result, created_at)
            tx.commit()
            return result

    def _recheck(self, tx: SqliteUnitOfWork, session_id: str, config: dict[str, Any], binding: ProviderBinding) -> None:
        workspace = tx.execute("""SELECT w.*, s.archived_at FROM sessions AS s JOIN workspaces AS w
                                  ON w.id=s.workspace_id WHERE s.id=?""", (session_id,)).fetchone()
        if (workspace is None or workspace["archived_at"] is not None
                or any(workspace[key] != config[key] for key in ("canonical_root", "root_identity"))
                or workspace["id"] != config["workspace_id"]):
            raise RunCreationError("WORKSPACE_IDENTITY_CHANGED")
        provider = tx.execute("""SELECT p.* FROM provider_configurations AS p
                                 JOIN provider_configuration_heads AS h USING(config_id,config_version)
                                 WHERE p.config_id=? AND p.config_version=? AND h.revoked_at IS NULL""",
                              (binding.config_id, binding.config_version)).fetchone()
        if provider is None or any(provider[key] != value for key, value in asdict(binding).items()):
            raise RunCreationError("PROVIDER_BINDING_REVOKED")
        ref = config["catalog"]["manifest_ref"]
        catalog = tx.execute("SELECT * FROM catalog_artifacts WHERE id=? AND owner_id=?",
                             (ref["artifact_id"], config["catalog_owner_id"])).fetchone()
        if catalog is None or (catalog["content_hash"], catalog["size"], catalog["classification"]) != (
            ref["sha256"], ref["size_bytes"], ref["classification"],
        ):
            raise RunCreationError("TOOL_CATALOG_MISMATCH")
        for entry in config["tools"]:
            tool = entry["tool"]
            row = tx.execute("""SELECT d.tool_ref,d.definition,a.status,a.revision FROM tool_definitions AS d
                                JOIN tool_availability AS a USING(tool_id,version,owner_id)
                                WHERE d.tool_id=? AND d.version=? AND d.owner_id=?""",
                             (tool["tool_id"], tool["version"], config["catalog_owner_id"])).fetchone()
            if (row is None or loads(row["tool_ref"]) != tool or row["status"] != "enabled"
                    or row["revision"] != entry["availability_revision"]
                    or not self._supports_tool(tool, loads(row["definition"]))):
                raise RunCreationError("TOOL_AVAILABILITY_CHANGED")

    @staticmethod
    def _sources(tx: SqliteUnitOfWork, session_id: str, ids: list[str]) -> list[dict[str, Any]]:
        sources = []
        for message_id in ids:
            row = tx.execute("SELECT * FROM messages WHERE id=? AND session_id=?", (message_id, session_id)).fetchone()
            if row is None or row["status"] != "final" or row["usage_class"] == "superseded":
                raise RunCreationError("SOURCE_MESSAGE_NOT_ELIGIBLE")
            if row["source_input_entry_id"] is not None:
                raise RunCreationError("SOURCE_INPUT_LEDGER_UNAVAILABLE")
            if row["role"] == "assistant":
                run = tx.execute("SELECT * FROM runs WHERE id=?", (row["run_id"],)).fetchone()
                if (row["usage_class"] != "run_result" or run is None or run["status"] not in _TERMINAL
                        or "result_message_id" not in run.keys() or run["result_message_id"] != message_id):
                    raise RunCreationError("SOURCE_MESSAGE_NOT_ELIGIBLE")
            elif row["run_id"] is not None:
                initial = tx.execute("SELECT 1 FROM run_inputs WHERE run_id=? AND trigger_message_id=?",
                                     (row["run_id"], message_id)).fetchone()
                if initial is None:
                    raise RunCreationError("SOURCE_MESSAGE_NOT_ELIGIBLE")
            optional = {"content", "content_ref", "content_hash", "partial_reason"}
            source = {key: row[key] for key in row.keys()
                      if key != "ordinal" and (key not in optional or row[key] is not None)}
            if row["content"] is not None:
                source["content_hash"] = _hash(row["content"])
            else:
                ref = tx.execute("SELECT * FROM artifacts WHERE id=? AND run_id=?", (row["content_ref"], row["run_id"])).fetchone()
                if ref is None or ref["classification"] != "redacted_projection" or ref["content_hash"] != row["content_hash"]:
                    raise RunCreationError("SOURCE_MESSAGE_NOT_ELIGIBLE")
            sources.append(source)
        return sources

    def configuration(self, run_id: str) -> dict[str, Any]:
        validate("common.schema.json", run_id, "Id", version=2)
        with self._database.snapshot() as connection:
            row = connection.execute("SELECT * FROM run_configurations WHERE run_id=?", (run_id,)).fetchone()
            if row is None:
                raise RunCreationError("RUN_CONFIGURATION_UNAVAILABLE")
            if _hash(row["config_snapshot"]) != row["config_hash"]:
                raise RunCreationError("RUN_CONFIGURATION_CORRUPT")
            return cast(dict[str, Any], loads(row["config_snapshot"]))

    def get(self, run_id: str) -> dict[str, Any]:
        validate("common.schema.json", run_id, "Id", version=2)
        with self._database.snapshot() as connection:
            row = connection.execute("""SELECT r.*, c.config_snapshot, c.config_hash FROM runs AS r
                                        JOIN run_configurations AS c ON c.run_id=r.id WHERE r.id=?""", (run_id,)).fetchone()
            if row is None:
                raise RunCreationError("RUN_CONFIGURATION_UNAVAILABLE")
            if _hash(row["config_snapshot"]) != row["config_hash"]:
                raise RunCreationError("RUN_CONFIGURATION_CORRUPT")
            return run_projection(row, loads(row["config_snapshot"]))

    def input_snapshot(self, run_id: str) -> dict[str, Any]:
        validate("common.schema.json", run_id, "Id", version=2)
        with self._database.snapshot() as connection:
            row = connection.execute("SELECT * FROM run_inputs WHERE run_id=?", (run_id,)).fetchone()
            if row is None or _hash(row["input_snapshot"]) != row["input_hash"]:
                raise RunCreationError("RUN_INPUT_UNAVAILABLE")
            return cast(dict[str, Any], loads(row["input_snapshot"]))
