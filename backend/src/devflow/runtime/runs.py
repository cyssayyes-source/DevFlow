"""Atomic Run creation from trusted, immutable configuration observations."""

from __future__ import annotations
from devflow.application.runs.stage import stage_creation
from devflow.infrastructure.sqlite.repositories.run_creation import SqliteCreationLedger
from devflow.application.common.errors import ArtifactError

from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
import sqlite3
from typing import TYPE_CHECKING, Any, cast

from contracts.logical_run_v1 import CONTRACT_VERSION as LOGICAL_RUN_CONTRACT
from contracts.tools_v2 import validate_tool_fact
from contracts.validation import loads, validate
from devflow.application.common.errors import RunCreationError as RunCreationError
from devflow.infrastructure.sqlite.repositories.messages import MessageRepository
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.application.runs import history, query
from devflow.infrastructure.sqlite.repositories.run_history import SqliteHistoryReader
from devflow.application.runs.create import (
    PreparedRun as PreparedRun, require_creation_intent, validate_creation, validate_request,
)
from devflow.application.runs.snapshots import encode_snapshot as _encode, snapshot_hash as _hash
from devflow.infrastructure.sqlite.repositories import runs as run_repository
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.runtime.health import HealthGate
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.credentials import ProviderBinding
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.tools.types import ToolCatalogSnapshot, ToolDefinition, ToolRef
from devflow.tools.registry import ToolRegistry
from devflow.workspaces.service import WorkspaceRoot

if TYPE_CHECKING:
    from devflow.runtime.run_profiles import FrozenRunProfile, TrustedRunProfiles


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
        health: HealthGate | None = None,
    ) -> None:
        self._database, self._metadata, self._observe_root = database, metadata, observe_root
        self._messages = MessageRepository(database)
        self._health = health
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

    def require_ready(self) -> None:
        if self._health is not None:
            state = self._health.snapshot()
            if state.status != "healthy" or state.maintenance_reasons:
                raise AdmissionDenied("BACKEND_NOT_READY")

    @contextmanager
    def operation(self) -> Iterator[None]:
        with self._health.lifecycle.operation() if self._health is not None else nullcontext():
            try:
                yield
            except (RunCreationError, IdempotencyConflict):
                raise
            except (sqlite3.DatabaseError, StorageError, ArtifactError):
                if self._health is not None:
                    self._health.storage_fault("RUN_CREATION_STORAGE_FAILED")
                raise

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
        with self.operation():
            return self._prepare(session_id, request, binding=binding, catalog=catalog,
                graph_version=graph_version, state_schema_version=state_schema_version,
                capabilities=capabilities, permission_preset=permission_preset)

    def _prepare(
        self, session_id: str, request: dict[str, Any], *, binding: ProviderBinding,
        catalog: ToolCatalogSnapshot, graph_version: str, state_schema_version: int,
        capabilities: frozenset[str], permission_preset: str = "ask",
    ) -> PreparedRun:
        self.require_ready()
        validate("common.schema.json", session_id, "Id", version=2)
        logical = validate_request(request)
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
        logical_graphs = {LOGICAL_RUN_GRAPH_VERSION: LOGICAL_RUN_STATE_VERSION,
                          FALLBACK_GRAPH_VERSION: FALLBACK_STATE_VERSION}
        if (logical != (graph_version in logical_graphs)
                or logical and (type(state_schema_version) is not int
                                or state_schema_version != logical_graphs[graph_version])):
            raise RunCreationError("RUN_PROFILE_LIMIT_MODE_MISMATCH")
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
            "schema_version": 2 if logical else 1, "workspace_id": workspace["id"],
            "canonical_root": observed.canonical_root, "root_identity": observed.identity_key,
            "graph_version": graph_version, "state_schema_version": state_schema_version,
            "execution_mode": "controlled_local", "permission_preset": "ask",
            "provider_binding": asdict(binding), "model": request["model"],
            "catalog": catalog, "catalog_owner_id": artifact["owner_id"], "tools": tools,
            "capabilities": sorted(capabilities),
            **({"execution_limits": request["execution_limits"]} if logical else {"budget": request["budget"]}),
        }
        approved_patch_tools = [entry["tool"] for entry in tools if _encode(entry["tool"]) in self._patch_tools]
        if approved_patch_tools:
            configuration["patch_tools"] = approved_patch_tools
        approved_process_tools = [entry["tool"] for entry in tools if _encode(entry["tool"]) in self._process_tools]
        if approved_process_tools:
            configuration["process_tools"] = approved_process_tools
        self.require_ready()
        return PreparedRun(session_id, request_json, binding, _encode(configuration), self._issuer)

    def prepare_profiled(self, session_id: str, request: dict[str, Any], *, profile: FrozenRunProfile) -> PreparedRun:
        """Only trusted composition supplies a profile; HTTP supplies a selection."""
        with self.operation():
            return self._prepare_profiled(session_id, request, profile=profile)

    def _prepare_profiled(self, session_id: str, request: dict[str, Any], *, profile: FrozenRunProfile) -> PreparedRun:
        from devflow.runtime.run_profiles import FrozenRunProfile

        self.require_ready()
        if type(profile) is not FrozenRunProfile:
            raise RunCreationError("RUN_PROFILE_REQUIRED")
        validate_request(request)
        profile.check_request(request)
        profile.require_current_instructions()
        value = profile.document()
        prepared = self._prepare(session_id, request, binding=ProviderBinding(**value["provider_binding"]),
            catalog=value["tool_catalog"], graph_version=value["graph_version"],
            state_schema_version=value["state_schema_version"], capabilities=frozenset(value["capabilities"]))
        configuration = loads(prepared.configuration)
        configured_tools = [entry["tool"] for entry in configuration["tools"]]
        if any(entry["tool"] not in configured_tools for entry in value["actor_tools"]):
            raise RunCreationError("RUN_PROFILE_TOOL_MISMATCH")
        configuration["runtime_profile"] = value
        configuration["runtime_profile_hash"] = profile.sha256
        return PreparedRun(prepared.session_id, prepared.request, prepared.binding, _encode(configuration), self._issuer)

    def create_profiled(self, session_id: str, request: dict[str, Any], *, idempotency_key: str,
                        profiles: TrustedRunProfiles) -> dict[str, Any]:
        with self.operation():
            validate_creation(session_id, request, idempotency_key)
            request = loads(_encode(request))
            with self._database.transaction() as tx:
                self._check_creation_key(tx, session_id, idempotency_key)
                receipt = tx.find_receipt("create_run:" + session_id, idempotency_key, request)
                if receipt is not None:
                    return cast(dict[str, Any], receipt.response_body)
            self.require_ready()
            prepared = self._prepare_profiled(session_id, request, profile=profiles.select(request["model"]))
            return self._create(session_id, request, idempotency_key=idempotency_key, prepared=prepared)

    def create(
        self, session_id: str, request: dict[str, Any], *, idempotency_key: str,
        prepared: PreparedRun | None = None,
    ) -> dict[str, Any]:
        with self.operation():
            return self._create(session_id, request, idempotency_key=idempotency_key, prepared=prepared)

    def _create(self, session_id: str, request: dict[str, Any], *, idempotency_key: str,
                prepared: PreparedRun | None = None) -> dict[str, Any]:
        with self._database.transaction() as tx:
            result = self.stage_creation(tx, session_id, request, idempotency_key=idempotency_key, prepared=prepared)
            tx.commit()
            return result

    @staticmethod
    def _check_creation_key(tx: SqliteUnitOfWork, session_id: str, key: str,
                            creation_intent_id: str | None = None) -> None:
        require_creation_intent(run_repository.creation_intent(tx, session_id, key), creation_intent_id)

    def stage_creation(self, tx: SqliteUnitOfWork, session_id: str, request: dict[str, Any], *,
                   idempotency_key: str, prepared: PreparedRun | None = None,
                   creation_intent_id: str | None = None, expected_sources: str | None = None) -> dict[str, Any]:
        """Stage creation in the caller's transaction without committing it."""
        return stage_creation(
            SqliteCreationLedger(tx, self._messages), session_id, request, idempotency_key=idempotency_key,
            prepared=prepared, issuer=self._issuer, creation_intent_id=creation_intent_id,
            expected_sources=expected_sources, require_ready=self.require_ready,
            recheck=lambda config, binding: self.recheck(tx, session_id, config, binding),
        )

    def recheck(self, tx: SqliteUnitOfWork, session_id: str, config: dict[str, Any], binding: ProviderBinding) -> None:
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
    def selected_sources(tx: SqliteUnitOfWork, session_id: str, request: dict[str, Any]) -> list[dict[str, Any]]:
        return history.selected_sources(SqliteHistoryReader(tx), session_id, request)

    def configuration(self, run_id: str) -> dict[str, Any]:
        validate("common.schema.json", run_id, "Id", version=2)
        with self._database.snapshot() as connection:
            return query.configuration(run_repository.configuration(connection, run_id))

    def runtime_profile(self, run_id: str) -> FrozenRunProfile:
        """Read original settings; legacy Runs never inherit the current preset."""
        from devflow.runtime.run_profiles import FrozenRunProfile
        from devflow.tools.validation import canonical_bytes

        config = self.configuration(run_id)
        if "runtime_profile" not in config:
            raise RunCreationError("RUN_PROFILE_REQUIRED")
        profile = FrozenRunProfile(canonical_bytes(config["runtime_profile"]))
        value = profile.document()
        if (profile.sha256 != config.get("runtime_profile_hash")
                or value["provider_binding"] != config["provider_binding"]
                or value["tool_catalog"] != config["catalog"]
                or any(value[key] != config[key] for key in ("graph_version", "state_schema_version", "capabilities"))
                or any(entry["tool"] not in [item["tool"] for item in config["tools"]]
                       for entry in value["actor_tools"])):
            raise RunCreationError("RUN_PROFILE_MISMATCH")
        profile.check_request({"model": config["model"], "execution_mode": config["execution_mode"],
            **({"contract_version": LOGICAL_RUN_CONTRACT, "execution_limits": config["execution_limits"]}
               if config["schema_version"] == 2 else {"budget": config["budget"]})})
        return profile

    def get(self, run_id: str) -> dict[str, Any]:
        validate("common.schema.json", run_id, "Id", version=2)
        with self._database.snapshot() as connection:
            return query.project(run_repository.configured_run(connection, run_id))

    def input_snapshot(self, run_id: str) -> dict[str, Any]:
        validate("common.schema.json", run_id, "Id", version=2)
        with self._database.snapshot() as connection:
            return query.input_snapshot(run_repository.input_snapshot(connection, run_id))
