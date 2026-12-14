"""Opt-in desktop execution from already reviewed, persisted local profiles."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from contracts.validation import loads
from devflow.application.workspace_protection.service import WorkspaceProtectionService
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.checkpoints.sqlite import TrackedSqliteSaver
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.workspace.protection_store import ProtectionObjects
from devflow.infrastructure.workspace.protection.scanner import WorkspaceScanner
from devflow.infrastructure.workspace.protection.shadow_git import ShadowGitRepository
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.infrastructure.sqlite.repositories.workspace_protection import SqliteWorkspaceProtectionRepository
from devflow.memory.context_source import WorkspaceExperienceSource
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.desktop_profiles import DesktopProfileRegistry
from devflow.runtime.execution_owner import AgentExecutionOwner, GRAPH_VERSION, STATE_SCHEMA_VERSION
from devflow.runtime.execution_shutdown import ExecutionShutdown
from devflow.runtime.health import HealthGate
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.runtime.models import ModelProtocol
from devflow.runtime.native_catalog import InstalledNativeCatalog, NativeReadCatalog
from devflow.runtime.native_agent_catalog import InstalledAgentCatalog, NativeAgentCatalog
from devflow.runtime.observation_bindings import ObservationBinding
from devflow.runtime.local_index_runtime import LocalIndexRuntime
from devflow.runtime.patches import NativePatchBinding
from devflow.runtime.processes import NativeProcessBinding
from devflow.runtime.owners import BackendOwner
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.backend_process import BackendProcessProbe
from devflow.runtime.ports.credentials import ProviderBinding
from devflow.runtime.ports.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.runtime.ports.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.runtime.ports.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.runtime.ports.storage import StorageError
from devflow.runtime.ports.telemetry_product import RunTelemetryObserver
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.runtime.run_credentials import RunCredentialStore
from devflow.runtime.run_profiles import TrustedRunProfiles
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import NativeReadBinding
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes
from devflow.workspaces.service import WorkspaceRoot


@dataclass(frozen=True, slots=True)
class DesktopExecutionOptions:
    """Trusted Python configuration, never parsed from renderer or handshake data.

    Profiles and tool definitions must already be registered in this data domain.
    This object neither registers configuration nor conveys a per-Run grant.
    """

    profiles: TrustedRunProfiles
    bindings: tuple[NativeReadBinding, ...]
    projection_policy: ApprovalRedactionPolicy
    model_protocol: ModelProtocol = ModelProtocol.GENERIC_V2
    agent_catalog: InstalledAgentCatalog | None = None

    def __post_init__(self) -> None:
        if (type(self.profiles) is not TrustedRunProfiles or not 0 <= len(self.profiles.profiles) <= 64
                or type(self.bindings) is not tuple or len(self.bindings) > 128
                or any(type(binding) is not NativeReadBinding for binding in self.bindings)
                or type(self.projection_policy) is not ApprovalRedactionPolicy
                or type(self.model_protocol) is not ModelProtocol
                or self.model_protocol not in (ModelProtocol.GENERIC_V2, ModelProtocol.ATTEMPT_V1)):
            raise ValueError("Explicit bounded desktop execution configuration is required")
        if self.agent_catalog is not None and (type(self.agent_catalog) is not InstalledAgentCatalog
                or self.model_protocol != ModelProtocol.ATTEMPT_V1
                or self.bindings != self.agent_catalog.bindings):
            raise ValueError("The original logical agent catalog and read bindings are required")


@dataclass(frozen=True, slots=True)
class DesktopExecution:
    owner: AgentExecutionOwner
    intents: RunCreationIntentService
    shutdown: ExecutionShutdown
    protection: WorkspaceProtectionService


def compose_desktop_execution(options: DesktopExecutionOptions, *, database: SqliteDatabase,
        health: HealthGate, lease: DataDirectoryLease, store: LocalArtifactStore,
        saver: TrackedSqliteSaver, probe: BackendProcessProbe,
        observe_root: Callable[[str], WorkspaceRoot], instance_id: str,
        profile_registry: DesktopProfileRegistry | None = None,
        http_transport_factory: Callable[[FrozenModelDispatchSpec], httpx.AsyncBaseTransport] | None = None,
        index_runtime: LocalIndexRuntime | None = None,
        telemetry: RunTelemetryObserver | None = None,
        experiences: WorkspaceExperienceSource | None = None,
        ) -> DesktopExecution:
    """Build the same original service family after startup reconciliation.

    The optional transport is a trusted composition injection for offline
    integration tests. It is not selected by any HTTP request or profile field.
    """
    if type(options) is not DesktopExecutionOptions:
        raise TypeError("Trusted desktop execution options are required")
    logical = options.model_protocol == ModelProtocol.ATTEMPT_V1
    agent_catalog = options.agent_catalog
    if profile_registry is not None:
        if (type(profile_registry) is not DesktopProfileRegistry
                or profile_registry.database is not database or profile_registry.health is not health
                or profile_registry.lease is not lease or profile_registry.catalog.bindings != options.bindings
                or (type(profile_registry.catalog) is not InstalledNativeCatalog if agent_catalog is None
                    else profile_registry.catalog != agent_catalog)
                or profile_registry.logical != logical
                or profile_registry.snapshot() != options.profiles):
            raise ValueError("The original registry and initial profile snapshot are required")
    elif not options.profiles.profiles:
        raise ValueError("Empty profiles require an original dynamic registry")
    metadata = (NativeReadCatalog(database, store).metadata if agent_catalog is None
                else NativeAgentCatalog(database, store).metadata)
    configurations = SqliteProviderConfigurations(database)
    registry = ToolRegistry(metadata.read_artifact, metadata.availability)
    bindings: dict[bytes, NativeReadBinding | NativePatchBinding | NativeProcessBinding | ObservationBinding] = {
        canonical_bytes(loads(binding.tool)): binding for binding in options.bindings}
    if len(bindings) != len(options.bindings):
        raise AdmissionDenied("EXECUTION_TOOL_BINDING_MISMATCH")
    capabilities = {"workspace_read"}
    if agent_catalog is not None:
        additional: tuple[NativePatchBinding | NativeProcessBinding | ObservationBinding, ...] = (
            agent_catalog.patch_binding, agent_catalog.process_binding,
            *agent_catalog.text_bindings, *agent_catalog.observation_bindings, *agent_catalog.index_bindings,
            *agent_catalog.skill_bindings)
        for extra_binding in additional:
            bindings[canonical_bytes(loads(extra_binding.tool))] = extra_binding
        capabilities.update(("workspace_write", "process_execute"))
    for profile in options.profiles.profiles:
        profile.require_current_instructions()
        value: dict[str, Any] = profile.document()
        versions = ({(2, LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION),
                     (3, FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)} if logical else {
            (1, GRAPH_VERSION, STATE_SCHEMA_VERSION), (1, CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION)})
        if ((value["version"], value["graph_version"], value["state_schema_version"]) not in versions
                or not set(value["capabilities"]) <= capabilities):
            raise AdmissionDenied("EXECUTION_PROFILE_UNSUPPORTED")
        if agent_catalog is not None and value["tool_catalog"] != agent_catalog.snapshot:
            raise AdmissionDenied("EXECUTION_TOOL_BINDING_MISMATCH")
        try:
            configurations.require_current(ProviderBinding(**value["provider_binding"]))
        except (ValueError, TypeError, KeyError) as error:
            raise StorageError("EXECUTION_CONFIGURATION_CORRUPT") from error
        model = value["model_binding"]["profile"]
        selection = {key: model[key] for key in ("provider_id", "model_id", "api_profile")}
        selection["configuration_ref"] = value["provider_binding"]["config_id"]
        if options.profiles.select(selection) != profile:
            raise AdmissionDenied("RUN_PROFILE_AMBIGUOUS")
        for entry in value["actor_tools"]:
            tool = entry["tool"]
            binding = bindings.get(canonical_bytes(tool))
            if binding is None:
                raise AdmissionDenied("EXECUTION_TOOL_BINDING_UNAVAILABLE")
            registry.register(tool)
            definition = registry.resolve(value["tool_catalog"], tool)
            if definition["origin"] != {"kind": "native", "handler_key": binding.handler_key,
                    "implementation_digest": binding.implementation_digest}:
                raise AdmissionDenied("EXECUTION_TOOL_BINDING_MISMATCH")
    backend = BackendOwner(database, lease, saver, probe,
        worker_id="worker_" + uuid4().hex, instance_id=instance_id)
    backend.register(now=datetime.now(timezone.utc))
    scheduler = RunScheduler(database, health, lease, worker_id=backend.worker_id, owner=backend)
    from shutil import which
    git_path = which("git")
    cache_root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "DevFlow" / "shadow-git"
    protection_objects = ProtectionObjects(cache_root)
    protection = WorkspaceProtectionService(
        transactions=database,
        store=store,
        objects=protection_objects,
        shadow_git=ShadowGitRepository(None if git_path is None else Path(git_path).resolve(), protection_objects),
        repository=SqliteWorkspaceProtectionRepository(database),
        registry=SqliteArtifactRegistry(database),
        workspace_factory=WindowsWorkspace,
        scanner=WorkspaceScanner(protection_objects),
    )
    scheduler.protection = protection
    runs = RunService(database, metadata, observe_root=observe_root, health=health,
        patch_tools=() if agent_catalog is None else tuple(agent_catalog.tools[name]
            for name in ("apply_patch", "write_file", "edit_file")),
        process_tools=() if agent_catalog is None else (agent_catalog.tools["execute_process"],))
    intents = RunCreationIntentService(runs, options.profiles, backend,
        profile_loader=None if profile_registry is None else profile_registry.snapshot)
    credentials = RunCredentialStore(scheduler, intents)
    owner = AgentExecutionOwner(scheduler, runs, store, saver, bindings=options.bindings,
        patch_binding=None if agent_catalog is None else agent_catalog.patch_binding,
        process_binding=None if agent_catalog is None else agent_catalog.process_binding,
        text_bindings=() if agent_catalog is None else agent_catalog.text_bindings,
        observation_bindings=() if agent_catalog is None else
            (*agent_catalog.observation_bindings, *agent_catalog.index_bindings, *agent_catalog.skill_bindings),
        index_runtime=index_runtime,
        index_build_tool=None if agent_catalog is None or not agent_catalog.index_bindings else
            agent_catalog.tools["build_index"],
        projection_policy=options.projection_policy, credential_store=credentials,
        http_transport_factory=http_transport_factory, model_protocol=options.model_protocol,
        telemetry=telemetry, experiences=experiences)
    return DesktopExecution(owner, intents, ExecutionShutdown(owner), protection)
