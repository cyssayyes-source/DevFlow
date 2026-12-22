"""Trusted desktop composition and ownership of the backend process lifetime."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import os
from pathlib import Path
import sqlite3
import stat
import sys
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import contracts
from devflow.api.content import ProjectionContentService
from devflow.api.desktop import DesktopSession
from devflow.application.common.lifecycle import DrainFacts
from devflow.api.memory import CANDIDATE_CAPABILITY, CAPABILITY as MEMORY_CAPABILITY, MemoryApi
from devflow.api.skill_sources import CAPABILITY as SKILL_SOURCES_CAPABILITY
from devflow.api.owner import OwnerWatch
from devflow.api.observation import ObservationApi
from devflow.api.pipe import write_listening_pipe
from devflow.api.transport.server import DesktopHttpServer
from devflow.api.workbench import WorkbenchApi
from devflow.application.conversations.service import ConversationService
from devflow.infrastructure.sqlite.repositories.conversations import SqliteConversationStore
from devflow.application.workbench.service import WorkbenchQueries
from devflow.infrastructure.sqlite.repositories.workbench import SqliteWorkbenchStore
from devflow.application.workspaces.registration import WorkspaceRegistrationService
from devflow.infrastructure.sqlite.repositories.workspace_registration import SqliteWorkspaceRegistrationStore
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.checkpoints.layout import ReadOnlyPreflight
from devflow.infrastructure.checkpoints.sqlite import _StoreLease, open_checkpoint_store
from devflow.infrastructure.execution.windows import WindowsExecutionBackend
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.application.memory.candidates import MemoryCandidateService
from devflow.application.memory.service import MemoryService
from devflow.infrastructure.sqlite.repositories.memory import SqliteMemoryStore
from devflow.infrastructure.sqlite.repositories.memory_candidates import SqliteMemoryCandidateStore
from devflow.memory.context_source import WorkspaceExperienceSource
from devflow.infrastructure.sqlite.repositories.memory import verify_search_index
from devflow.infrastructure.memory.workspace_version import WorkspaceMemoryVersions
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.health import HealthGate
from devflow.application.runs.observation import RunQueries
from devflow.infrastructure.sqlite.repositories.observation import SqliteObservationStore
from devflow.infrastructure.sqlite.repositories.accounting import read_budget, read_loop_accounting, read_run_limits
from devflow.application.common.artifacts import ArtifactAccessDenied
from devflow.application.common.errors import MigrationError, StorageError
from devflow.workspaces.policy import is_permitted_workspace_path
from devflow.integrations.telemetry.composition import compose_local_telemetry, compose_telemetry
from devflow.integrations.telemetry.settings import TelemetrySettings
from devflow.integrations.telemetry.worker import TelemetryBinding
from devflow.application.common.credentials import SecretValue
from devflow.infrastructure.workspace.registration import WindowsWorkspaceObserver

if TYPE_CHECKING:
    import httpx
    from contextlib import ExitStack
    from devflow.runtime.execution_owner import ExecutionTools, ToolAssembly
    from devflow.runtime.desktop_execution import DesktopExecution, DesktopExecutionOptions
    from devflow.runtime.desktop_profiles import DesktopProfileRegistry
    from devflow.runtime.local_index_runtime import LocalIndexRuntime
    from devflow.application.tool_execution.ports import ExecutionBackendFactory
    from devflow.application.tool_execution.backend_process import BackendProcessProbe
    from devflow.application.skills.ports import SkillCatalogSource
    from devflow.application.workspace_protection.service import WorkspaceProtectionService
    from devflow.infrastructure.checkpoints.sqlite import TrackedSqliteSaver
    from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
    from devflow.integrations.telemetry.ports_product import RunTelemetryObserver
    from devflow.workspaces.models import WorkspaceRoot
    from devflow.runtime.model_dispatch import FrozenModelDispatchSpec


VERSIONS = {"api": 2, "event": 2, "hitl": 1, "question": 1, "tools": 2, "graph": 1}
CAPABILITIES = ("desktop.lifecycle", "projection.read", "run.observe", "workbench.read", "workbench.create",
                "artifacts.read", MEMORY_CAPABILITY, CANDIDATE_CAPABILITY)

# An unsuccessful close cannot release ownership. Keep both the actual
# inspection and its leases reachable until process teardown or verified cleanup.
_FAILED_CHECKPOINT_PREFLIGHTS: list[tuple[_StoreLease, ReadOnlyPreflight, DataDirectoryLease | None]] = []


def compose_execution_tools(config: ToolAssembly, initialization: ExitStack) -> ExecutionTools:
    """Bind journals, validation and approval to the same gateway before any Run starts.

    The owner retains the cleanup stack until the entire graph and model family is ready.
    Keep optional agent imports out of desktop observation-only startup.
    """
    from dataclasses import replace
    from devflow.agent.state.ports import GraphIdentity
    from devflow.runtime.execution_owner import ExecutionTools
    from devflow.runtime.observation_bindings import ObservationBinding, ObservationHandler
    from devflow.skills.tool_observation import SkillToolObservation
    from devflow.runtime.validation_agent_sources import ValidationAgentSources
    from devflow.runtime.validation_records import ValidationJournal
    from devflow.application.tool_execution.validation_calls import ValidationToolCalls
    from devflow.runtime.validation_tool_calls import WorkspaceValidationPolicyAdapter
    from devflow.runtime.approval_display import ApprovalDisplayService
    from devflow.runtime.human import HumanWaitService
    from devflow.runtime.inputs import InputService
    from devflow.runtime.observation_gateway import ObservationGateway
    from devflow.runtime.local_index_bindings import LocalIndexBuildJob
    from devflow.runtime.patches import PatchJournal
    from devflow.runtime.processes import ProcessJournal
    from devflow.runtime.role_candidates import RoleCandidateService
    from devflow.runtime.tool_cycle import ToolCallVerifier, ToolCycleService
    from devflow.runtime.tools import ReadOnlyToolGateway
    from devflow.runtime.workspace_validation import WorkspaceValidationPolicies

    scheduler, runs, store = config.scheduler, config.runs, config.store
    metadata = runs.metadata
    validation_policies = WorkspaceValidationPolicies(scheduler, store)
    process_binding, backend_factory = config.process_binding, config.backend_factory
    patch_binding, index_runtime = config.patch_binding, config.index_runtime
    process = None
    if process_binding is not None:
        if backend_factory is None:
            raise ValueError("Process binding requires an execution backend factory")
        process = ProcessJournal(scheduler, runs, metadata, store, binding=process_binding,
            backend_factory=backend_factory, validation=ValidationJournal(scheduler, store))
        initialization.callback(process.close)
    sources = ValidationAgentSources(scheduler, store, catalog=metadata,
        validation_policies=validation_policies, skill_sources=config.skill_sources, experiences=config.experiences)
    roles = RoleCandidateService(scheduler, store, context=sources.role_context,
        source_check=sources.source_check, question_source_check=sources.question_source_check)
    verifier = ToolCallVerifier(roles, sources.source_check)
    journal = (None if patch_binding is None else
               PatchJournal(scheduler, runs, metadata, store, binding=patch_binding,
                   additional_bindings=config.text_bindings))

    def skill_factory(item: ObservationBinding) -> Callable[[GraphIdentity], ObservationHandler]:
        operation = item.reference()["tool_id"].removeprefix("native.")
        return lambda identity: SkillToolObservation(sources, identity, operation)

    bound_observations = tuple(replace(item, factory_for=skill_factory(item))
        if item.profile_id == "skill-tools-v1" else item for item in config.observation_bindings)
    observations = (None if not bound_observations else
        ObservationGateway(scheduler, runs, metadata, store, bindings=bound_observations,
            index_runtime=index_runtime, index_build_tool=config.index_build_tool,
            index_build=None if index_runtime is None else
                LocalIndexBuildJob(index_runtime.context, service=index_runtime.service)))
    tools = ReadOnlyToolGateway(scheduler, runs, metadata, store, bindings=config.bindings,
        patch=journal, process=process, call_check=verifier, observations=observations)
    verifier.validation = ValidationToolCalls(
        WorkspaceValidationPolicyAdapter(validation_policies), tools
    )
    human = HumanWaitService(scheduler, store, question_source_check=roles.question_check)
    inputs = InputService(scheduler, store, human)
    display = ApprovalDisplayService(scheduler.database, store, store, policy=config.projection_policy)
    tool_cycle = ToolCycleService(scheduler, roles, tools, human, store,
        verifier=verifier, display=display, patch=journal)
    return ExecutionTools(sources, tools, inputs, tool_cycle)


def compose_desktop_execution(options: DesktopExecutionOptions, *, database: SqliteDatabase,
        health: HealthGate, lease: DataDirectoryLease, store: LocalArtifactStore,
        protection: WorkspaceProtectionService, configurations: SqliteProviderConfigurations,
        saver: TrackedSqliteSaver, probe: BackendProcessProbe,
        observe_root: Callable[[str], WorkspaceRoot], instance_id: str,
        backend_factory: ExecutionBackendFactory | None = None,
        profile_registry: DesktopProfileRegistry | None = None,
        http_transport_factory: Callable[[FrozenModelDispatchSpec], httpx.AsyncBaseTransport] | None = None,
        index_runtime: LocalIndexRuntime | None = None,
        telemetry: RunTelemetryObserver | None = None,
        skill_sources: SkillCatalogSource,
        experiences: WorkspaceExperienceSource | None = None,
        context_selection: str | None = None,
        ) -> DesktopExecution:
    """Build the same original service family after startup reconciliation.

    The optional transport is a trusted composition injection for offline
    integration tests. It is not selected by any HTTP request or profile field.
    """
    from datetime import datetime, timezone
    from devflow.runtime.desktop_execution import DesktopExecution, require_execution_metadata
    from devflow.runtime.execution_owner import AgentExecutionOwner
    from devflow.runtime.execution_shutdown import ExecutionShutdown
    from devflow.runtime.owners import BackendOwner
    from devflow.runtime.run_creation_intents import RunCreationIntentService
    from devflow.runtime.run_credentials import RunCredentialStore
    from devflow.runtime.runs import RunService
    from devflow.runtime.scheduler import RunScheduler

    metadata = require_execution_metadata(
        options, database=database, health=health, lease=lease, store=store,
        protection=protection, configurations=configurations, skill_sources=skill_sources,
        profile_registry=profile_registry,
    )
    agent_catalog = options.agent_catalog
    backend = BackendOwner(database, lease, saver, probe,
        worker_id="worker_" + uuid4().hex, instance_id=instance_id)
    backend.register(now=datetime.now(timezone.utc))
    scheduler = RunScheduler(database, health, lease, worker_id=backend.worker_id, owner=backend)
    scheduler.protection = protection
    runs = RunService(database, metadata, observe_root=observe_root, health=health,
        context_selection=context_selection,
        patch_tools=() if agent_catalog is None else tuple(agent_catalog.tools[name]
            for name in ("apply_patch", "write_file", "edit_file")),
        process_tools=() if agent_catalog is None else (agent_catalog.tools["execute_process"],))
    intents = RunCreationIntentService(runs, options.profiles, backend,
        profile_loader=None if profile_registry is None else profile_registry.snapshot)
    credentials = RunCredentialStore(scheduler, intents, configurations=configurations)
    owner = AgentExecutionOwner(scheduler, runs, store, saver, bindings=options.bindings,
        patch_binding=None if agent_catalog is None else agent_catalog.patch_binding,
        backend_factory=backend_factory,
        process_binding=None if agent_catalog is None else agent_catalog.process_binding,
        text_bindings=() if agent_catalog is None else agent_catalog.text_bindings,
        observation_bindings=() if agent_catalog is None else
            (*agent_catalog.observation_bindings, *agent_catalog.index_bindings, *agent_catalog.skill_bindings),
        index_runtime=index_runtime,
        index_build_tool=None if agent_catalog is None or not agent_catalog.index_bindings else
            agent_catalog.tools["build_index"],
        tool_factory=compose_execution_tools, configurations=configurations,
        projection_policy=options.projection_policy, credential_store=credentials,
        http_transport_factory=http_transport_factory, model_protocol=options.model_protocol,
        telemetry=telemetry, skill_sources=skill_sources, experiences=experiences)
    return DesktopExecution(owner, intents, ExecutionShutdown(owner), protection)


def _run_queries(database: SqliteDatabase) -> RunQueries[sqlite3.Connection]:
    return RunQueries(SqliteObservationStore(database), limits=read_run_limits,
                      budget=read_budget, accounting=read_loop_accounting)


class _DesktopResources:
    """Stop reverse cleanup on failure; dependent leases cannot be released early."""

    def __init__(self) -> None:
        self._callbacks: list[Callable[[], Awaitable[None]]] = []
        self._task: asyncio.Task[None] | None = None

    def callback(self, callback: Callable[..., Any], *args: Any) -> None:
        async def close() -> None:
            callback(*args)
        self._callbacks.append(close)

    def push_async_callback(self, callback: Callable[[], Awaitable[None]]) -> None:
        self._callbacks.append(callback)

    async def close(self) -> None:
        async def close_original() -> None:
            while self._callbacks:
                await self._callbacks[-1]()
                self._callbacks.pop()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(close_original())
        task = self._task
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        task.result()
        if cancelled:
            raise asyncio.CancelledError


_RETAINED_DESKTOP_RESOURCES: list[_DesktopResources] = []


def _private_file(path: Path) -> None:
    if path.exists() or path.is_symlink():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or getattr(info, "st_file_attributes", 0) & 0x400:
            raise StorageError("Storage file is not an ordinary private file")


def _checkpoint_preflight(path: Path, *, directory_lease: DataDirectoryLease | None = None) -> None:
    """Reject incompatible stores before the saver can change WAL or create tables."""
    path = path.absolute()
    for suffix in ("", "-wal", "-shm", "-journal", ".driver.lock"):
        _private_file(Path(str(path) + suffix))
    if directory_lease is not None:
        directory_lease.require_held()
    inspection = ReadOnlyPreflight(path)
    lease = _StoreLease(path.with_name(path.name + ".driver.lock"))
    try:
        try:
            inspection.inspect()
            lease.require_held()
        except StorageError as error:
            raise MigrationError("Foreign or unsupported checkpoint database") from error
    finally:
        try:
            inspection.close()
            lease.close()
        except BaseException:
            _FAILED_CHECKPOINT_PREFLIGHTS.append((lease, inspection, directory_lease))
            raise


def _close_directory_lease(lease: DataDirectoryLease) -> None:
    if not any(directory is lease for _, _, directory in _FAILED_CHECKPOINT_PREFLIGHTS):
        lease.close()


class _ProjectionAccess:
    def __init__(self, session: DesktopSession, database: SqliteDatabase) -> None:
        self._session, self._database = session, database

    def authenticate(self, authorization: str | None) -> None:
        self._session.authenticate(authorization)

    def require_run_access(self, run_id: str) -> None:
        with self._database.snapshot() as connection:
            if connection.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone() is None:
                raise ArtifactAccessDenied("Run is unavailable in this application profile")


async def run_desktop(data_directory: Path, startup_document: bytes, *, owner_watch: OwnerWatch | None = None,
                      execution_options: DesktopExecutionOptions | None = None,
                      readonly_agent: bool = False,
                      logical_agent: bool = False,
                      logical_tools_agent: bool = False,
                      compaction_agent: bool = False,
                      memory_recall: bool = False,
                      context_selection: str | None = None,
                      http_transport_factory: Callable[[FrozenModelDispatchSpec], httpx.AsyncBaseTransport] | None = None,
                      telemetry_settings: TelemetrySettings | None = None,
                      telemetry_secret_reader: Callable[[TelemetryBinding], SecretValue] | None = None,
                      ) -> None:
    """The main process supplies the trusted directory and exclusive pipe request.

    Execution options are an explicit trusted Python capability. The opt-in CLI
    selects one packaged policy, never arbitrary profiles or factories. Combined
    tooling uses its separately selected CLI policy and catalog versions.
    Cancellation requests original shutdown and joins it before returning.
    """
    modes = (readonly_agent, logical_agent, logical_tools_agent, compaction_agent)
    if (any(type(mode) is not bool for mode in modes) or sum(modes) > 1
            or any(modes) and execution_options is not None):
        raise ValueError("Select one explicit desktop execution policy")
    if execution_options is None and not any(modes) and http_transport_factory is not None:
        raise ValueError("A model transport requires explicit desktop execution options")
    if type(memory_recall) is not bool:
        raise ValueError("Expected a boolean workspace recall setting")
    stop_requested = asyncio.Event()
    task = asyncio.create_task(_run_desktop(data_directory, startup_document, owner_watch=owner_watch,
        execution_options=execution_options, readonly_agent=readonly_agent, logical_agent=logical_agent,
        logical_tools_agent=logical_tools_agent, compaction_agent=compaction_agent,
        memory_recall=memory_recall, context_selection=context_selection,
        http_transport_factory=http_transport_factory, stop_requested=stop_requested,
        telemetry_settings=telemetry_settings, telemetry_secret_reader=telemetry_secret_reader))
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
            stop_requested.set()
    task.result()
    if cancelled:
        raise asyncio.CancelledError


async def _run_desktop(data_directory: Path, startup_document: bytes, *, owner_watch: OwnerWatch | None,
        execution_options: DesktopExecutionOptions | None,
        readonly_agent: bool,
        logical_agent: bool,
        logical_tools_agent: bool,
        compaction_agent: bool,
        memory_recall: bool,
        context_selection: str | None,
        http_transport_factory: Callable[[FrozenModelDispatchSpec], httpx.AsyncBaseTransport] | None,
        stop_requested: asyncio.Event,
        telemetry_settings: TelemetrySettings | None,
        telemetry_secret_reader: Callable[[TelemetryBinding], SecretValue] | None) -> None:
    health = HealthGate()
    exit_requested = asyncio.Event()
    stack = _DesktopResources()
    release_allowed = True
    try:
        lease = DataDirectoryLease(data_directory).__enter__()
        stack.callback(_close_directory_lease, lease)
        owner_task: asyncio.Task[str] | None = None
        if owner_watch is not None:
            owner_watch.require_alive()
            owner_task = asyncio.create_task(owner_watch.wait_lost(lambda: health.hold("desktop_owner_lost")))

            async def close_owner() -> None:
                owner_task.cancel()
                try:
                    await owner_task
                except asyncio.CancelledError:
                    pass
                finally:
                    owner_watch.close()

            stack.push_async_callback(close_owner)
        for name in ("business.sqlite3", "business.sqlite3-wal", "business.sqlite3-shm",
                     "checkpoints.sqlite3", "checkpoints.sqlite3-wal", "checkpoints.sqlite3-shm",
                     "checkpoints.sqlite3.driver.lock"):
            _private_file(lease.directory / name)
        checkpoint_path = lease.directory / "checkpoints.sqlite3"
        _checkpoint_preflight(checkpoint_path, directory_lease=lease)
        if sqlite3.sqlite_version_info < (3, 42, 0):
            raise StorageError("Memory requires SQLite 3.42 or newer for FTS secure deletion")
        database = SqliteDatabase(lease.directory / "business.sqlite3")
        database.initialize()
        verify_search_index(database)
        artifacts_path = lease.directory / "artifacts"
        artifacts_path.mkdir(exist_ok=True)
        registry = SqliteArtifactRegistry(database)
        store = LocalArtifactStore(artifacts_path, registry, catalog_registry=SqliteCatalogArtifactRegistry(database))
        checkpoint_context = open_checkpoint_store(checkpoint_path)
        try:
            saver = await checkpoint_context.__aenter__()
        except BaseException:
            # Initialization owns its actual cleanup. If its original lease is
            # still retained, preserve the enclosing data-directory lease too.
            try:
                check = _StoreLease(checkpoint_path.with_name(checkpoint_path.name + ".driver.lock"))
                check.close()
            except BaseException:
                release_allowed = False
            raise

        async def close_checkpoints() -> None:
            await saver.close()
            await checkpoint_context.__aexit__(None, None, None)

        stack.push_async_callback(close_checkpoints)
        # No process-capable Gateway is installed in this composition yet.
        supervisor = WindowsExecutionBackend(verify_reservation=lambda reservation: False)
        stack.callback(supervisor.close)

        execution = None
        execution_drained = False

        async def stop_local() -> DrainFacts:
            nonlocal execution_drained
            if execution is not None and not execution_drained:
                if not await execution.owner.stop_and_drain():
                    raise StorageError("Desktop execution cleanup is incomplete")
                execution_drained = True
            await asyncio.to_thread(supervisor.close)
            await saver.close()
            # ExecutionShutdown checks durable outcomes before this close;
            # metadata-only startup has no execution driver of its own.
            return DrainFacts(True, True, True, True, True, True, True)

        lifecycle = DesktopLifecycle(database, health, lease, stop_local, instance_id="backend_" + uuid4().hex)
        lifecycle.reconcile()
        memory_versions = WorkspaceMemoryVersions(database, permitted=is_permitted_workspace_path)
        workspace_observer = WindowsWorkspaceObserver(protected_roots=(
            lease.directory, Path(__file__).resolve().parents[1],
            Path(contracts.__file__).resolve().parent, Path(sys.executable).resolve().parent,
        ))
        capabilities = CAPABILITIES + (("desktop.owner_watch",) if owner_watch is not None else ())
        telemetry = (compose_local_telemetry(database, lease, defer_start=True)
            if telemetry_settings is None and telemetry_secret_reader is None else
            compose_telemetry(database, settings=telemetry_settings, secret_reader=telemetry_secret_reader,
                              defer_start=True))

        async def close_telemetry() -> None:
            stats = await asyncio.to_thread(telemetry.close, 2.0)
            if not stats.closed:
                raise StorageError("Optional telemetry resource cleanup is incomplete")

        stack.push_async_callback(close_telemetry)
        profile_registry = None
        logical_execution = False
        index_runtime = None
        index_management = None
        if logical_tools_agent or compaction_agent:
            from devflow.runtime.desktop_agent import prepare_desktop_agent
            from devflow.runtime.local_index_management import LocalIndexManagement
            from devflow.runtime.local_index_runtime import LocalIndexRuntime
            from devflow.runtime.local_index_service import LocalIndexService
            index_directory = lease.directory / "local-index"
            index_service = LocalIndexService(database, store)
            index_management = LocalIndexManagement(index_service, index_directory, require_held=lease.require_held)
            index_runtime = LocalIndexRuntime(index_service)
            execution_options, profile_registry = prepare_desktop_agent(database, health, lease, store,
                index=index_runtime, compaction=compaction_agent)
        elif readonly_agent or logical_agent:
            from devflow.runtime.desktop_readonly import prepare_desktop_readonly
            execution_options, profile_registry = prepare_desktop_readonly(database, health, lease, store,
                                                                          logical=logical_agent)
        if execution_options is not None:
            from shutil import which
            from devflow.infrastructure.execution.git_runner import GitCommandRunner
            from devflow.infrastructure.workspace.git import VERIFIED_GIT_VERSIONS
            from devflow.application.workspace_protection.service import WorkspaceProtectionService
            from devflow.infrastructure.sqlite.repositories.workspace_protection import SqliteWorkspaceProtectionRepository
            from devflow.infrastructure.workspace.protection.snapshots import ProtectionObjects
            from devflow.infrastructure.workspace.protection.scanner import WorkspaceScanner
            from devflow.infrastructure.workspace.protection.shadow_git import ShadowGitRepository
            from devflow.infrastructure.workspace.windows import WindowsWorkspace
            from devflow.infrastructure.execution.backend_process import WindowsBackendProcessProbe
            from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
            from devflow.runtime.models import ModelProtocol
            logical_execution = execution_options.model_protocol == ModelProtocol.ATTEMPT_V1
            probe = WindowsBackendProcessProbe()
            stack.callback(probe.close)
            git_path = which("git")
            cache_root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "DevFlow" / "shadow-git"
            protection_objects = ProtectionObjects(cache_root)
            protection = WorkspaceProtectionService(
                transactions=database,
                store=store,
                objects=protection_objects,
                shadow_git=ShadowGitRepository(
                    GitCommandRunner.discover(None if git_path is None else Path(git_path).resolve(),
                                              VERIFIED_GIT_VERSIONS), protection_objects,
                ),
                repository=SqliteWorkspaceProtectionRepository(database),
                registry=SqliteArtifactRegistry(database),
                workspace_factory=WindowsWorkspace,
                scanner=WorkspaceScanner(protection_objects),
            )
            from devflow.infrastructure.skills import SkillSourceStore
            from devflow.skills.registry import SkillSourceRegistry

            skill_registry = SkillSourceRegistry(SkillSourceStore(database), workspace_factory=WindowsWorkspace)
            # Composition re-verifies the original catalog and profile snapshot.
            # Reuse only idle read connections, closing the scope before Listening.
            with database.read_session():
                execution = compose_desktop_execution(execution_options, database=database, health=health,
                    lease=lease, store=store, saver=saver, probe=probe, observe_root=workspace_observer,
                    configurations=(profile_registry.configurations if profile_registry is not None
                                    else SqliteProviderConfigurations(database)),
                    protection=protection, skill_sources=skill_registry,
                    backend_factory=lambda verifier: WindowsExecutionBackend(verify_reservation=verifier),
                    instance_id=lifecycle.instance_id, profile_registry=profile_registry,
                    http_transport_factory=http_transport_factory, index_runtime=index_runtime, telemetry=telemetry,
                    context_selection=context_selection,
                    experiences=WorkspaceExperienceSource(database, memory_versions) if memory_recall else None)

            async def close_execution() -> None:
                nonlocal execution_drained
                assert execution is not None
                if not execution_drained:
                    if not await execution.owner.stop_and_drain():
                        raise StorageError("Desktop execution cleanup is incomplete")
                    execution_drained = True

            stack.push_async_callback(close_execution)
            lifecycle.bind_execution(execution.shutdown)
            capabilities += ("desktop-generation.v2" if logical_execution else "desktop-generation.v1", "run.control",
                "workspace-validation.v1", SKILL_SOURCES_CAPABILITY)
            if logical_execution:
                from devflow.api.generation import AUTOMATIC_HISTORY_CAPABILITY

                capabilities += ("logical-observation.v1", AUTOMATIC_HISTORY_CAPABILITY)
                if execution_options.agent_catalog is not None:
                    capabilities += ("logical-observation.v2",)
        if profile_registry is not None:
            capabilities += ("desktop-profiles.v4" if profile_registry.compaction else
                             "desktop-profiles.v3" if execution_options is not None and execution_options.agent_catalog is not None
                             else "desktop-profiles.v2" if logical_execution else "desktop-profiles.v1",)
        if index_management is not None:
            capabilities += ("local-index.v1",)
        session = DesktopSession(health, lifecycle, versions=VERSIONS, capabilities=capabilities, owner_watch=owner_watch)
        local_index_api = None
        if index_management is not None:
            from devflow.api.local_index import LocalIndexApi
            local_index_api = LocalIndexApi(session, index_management,
                owner=None if execution is None else execution.owner)
        content = ProjectionContentService(_ProjectionAccess(session, database), registry, store)
        generation = None
        controls = None
        profiles = None
        logical_observation = None
        workspace_validation = None
        skill_sources = None
        if execution is not None:
            from devflow.api.workspace_protection import WorkspaceProtectionApi
            from devflow.api.generation import GenerationApi
            from devflow.runtime.generation import GenerationService
            from devflow.api.controls import DesktopControlsApi
            from devflow.runtime.desktop_controls import DesktopControls
            generation = GenerationApi(session, GenerationService(execution.owner, execution.intents,
                execution.shutdown, instance_id=session.instance_id,
                contract_version="desktop-generation.v2" if logical_execution else "desktop-generation.v1"))
            controls = DesktopControlsApi(session, DesktopControls(execution.owner, execution.shutdown))
            workspace_protection = WorkspaceProtectionApi(session, execution.protection)
            from devflow.api.skill_sources import SkillSourcesApi
            skill_sources = SkillSourcesApi(session, skill_registry)
            from devflow.api.workspace_validation import WorkspaceValidationApi
            workspace_validation = WorkspaceValidationApi(session, execution.owner.validation_policies,
                owner=execution.owner)
            if logical_execution:
                from devflow.api.logical_observation import LogicalObservationApi
                logical_observation = LogicalObservationApi(session, _run_queries(database))
            if profile_registry is not None:
                from devflow.api.profiles import DesktopProfilesApi
                profiles = DesktopProfilesApi(session, profile_registry, intents=execution.intents, owner=execution.owner,
                    contract_version="desktop-profiles.v4" if profile_registry.compaction else
                    "desktop-profiles.v3" if execution_options is not None and execution_options.agent_catalog is not None
                    else "desktop-profiles.v2" if logical_execution else "desktop-profiles.v1")
        if stop_requested.is_set():
            return
        workbench = WorkbenchApi(
            workspaces=WorkspaceRegistrationService(
                SqliteWorkspaceRegistrationStore(database), observe_root=workspace_observer, health=health,
            ),
            conversations=ConversationService(SqliteConversationStore(database), health=health),
            queries=WorkbenchQueries(SqliteWorkbenchStore(database), health=health),
        )
        memory_store = SqliteMemoryStore(database)
        memory = MemoryApi(
            session, lifecycle, versions=memory_versions,
            records=lambda access: MemoryService(memory_store, access=access),
            candidates=lambda access: MemoryCandidateService(SqliteMemoryCandidateStore(database), access=access),
        )
        server = await DesktopHttpServer(session, content, on_safe_response=exit_requested.set,
                                         observation=ObservationApi(_run_queries(database), artifacts_enabled=True, health=health),
                                         workbench=workbench, generation=generation, profiles=profiles, controls=controls,
                                         logical_observation=logical_observation, local_index=local_index_api,
                                         workspace_validation=workspace_validation,
                                         workspace_protection=None if execution is None else workspace_protection,
                                         skill_sources=skill_sources,
                                         memory=memory).start()
        stack.push_async_callback(server.close)
        response = session.accept_startup(startup_document, host=server.host, port=server.port)
        release_allowed = False
        try:
            write_listening_pipe(sys.stdout.buffer, response, protocol_version=2 if owner_watch is not None else 1)
            # Spawn optional exporters only after the exclusive startup pipe is
            # closed: Windows children can otherwise retain its writer handle.
            try:
                telemetry.start()
            except Exception:
                await asyncio.to_thread(telemetry.close, 0.2)
            exit_task = asyncio.create_task(exit_requested.wait())
            stop_task = asyncio.create_task(stop_requested.wait())
            try:
                waits = [exit_task, stop_task] + ([owner_task] if owner_task is not None else [])
                await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
                if owner_task is not None and owner_task.done():
                    owner_task.result()
                if not exit_task.done():
                    session.owner_lost()
            finally:
                for waiter in (exit_task, stop_task):
                    waiter.cancel()
                    try:
                        await waiter
                    except asyncio.CancelledError:
                        pass
        finally:
            health.hold("backend_exit")
            if not lifecycle.shutdown_requested:
                session.owner_lost()
            await lifecycle.wait_shutdown()
            while True:
                if lifecycle.safe_to_exit():
                    release_allowed = True
                    break
                # Unknown outcomes remain inspectable. A later explicit shutdown
                # retry can finish, but a false drain never releases resources.
                exit_requested.clear()
                await exit_requested.wait()
                await lifecycle.wait_shutdown()
    finally:
        if not release_allowed:
            _RETAINED_DESKTOP_RESOURCES.append(stack)
        else:
            try:
                await stack.close()
            except BaseException:
                _RETAINED_DESKTOP_RESOURCES.append(stack)
                raise
