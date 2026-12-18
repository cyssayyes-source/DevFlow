"""Trusted composition of the original services for explicitly started Runs."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
from collections.abc import Callable, Coroutine
from contextlib import ExitStack
from dataclasses import dataclass, replace
import math
import sqlite3
from typing import Any, TYPE_CHECKING, TypeVar, cast

import httpx

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.logical_run import compile_logical_run_graph
from devflow.agent.fallback_run import compile_compaction_fallback_run_graph
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.agent.role_preparation import StoppedRolePreparationReader
from devflow.agent.run_graph import compile_controlled_run_graph, compile_run_graph
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.checkpoints.sqlite import TrackedSqliteSaver
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.application.tool_execution.ports import ExecutionBackendFactory
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials, RunModelArtifacts
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.validation_agent_sources import ValidationAgentSources
from devflow.runtime.validation_records import ValidationJournal
from devflow.application.tool_execution.validation_calls import ValidationToolCalls
from devflow.runtime.validation_tool_calls import WorkspaceValidationPolicyAdapter
from devflow.runtime.approval_display import ApprovalDisplayService, ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.compaction_driver import CompactionRunBoundary
from devflow.application.context.compaction_automatic import CompactionPolicy
from devflow.runtime.human import HumanWaitService
from devflow.runtime.inputs import InputService
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec, GenericModelDispatch, validate_dispatch_request
from devflow.runtime.models import ModelGateway, ModelProtocol
from devflow.runtime.observation_bindings import ObservationBinding, ObservationHandler
from devflow.runtime.observation_gateway import ObservationGateway
from devflow.runtime.local_index_bindings import LocalIndexBuildJob
from devflow.runtime.local_index_runtime import LocalIndexRuntime
from devflow.runtime.patches import NativePatchBinding, PatchJournal
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRecord, ArtifactRegistrar
from devflow.application.common.credentials import ProviderBinding
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.application.tool_execution.ports import ExecutionError
from devflow.agent.state.ports import GraphIdentity, GraphPort
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.models.ports import ModelBinding, ModelProvider
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.integrations.telemetry.ports_product import RunTelemetryObserver
from devflow.tools.types import ToolRef
from devflow.runtime.processes import NativeProcessBinding, ProcessJournal
from devflow.runtime.role_candidates import RoleCandidateService
from devflow.runtime.run_driver import RunDriver
from devflow.runtime.run_credentials import RunCredentialStore
from devflow.runtime.runs import RunCreationError, RunService
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tool_cycle import ToolCallVerifier, ToolCycleService
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.contracts import NativeReadBinding
from devflow.runtime.workspace_validation import WorkspaceValidationPolicies
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes

if TYPE_CHECKING:
    from devflow.memory.context_source import WorkspaceExperienceSource
    from devflow.application.skills.ports import SkillCatalogSource
    from devflow.runtime.compaction_owner import CompactionModelRouter, CompactionOwnerServices


GRAPH_VERSION = "devflow-run-graph-v1"
STATE_SCHEMA_VERSION = 3
_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
_ControlResult = TypeVar("_ControlResult")


@dataclass(slots=True)
class _RunHandle:
    identity: GraphIdentity
    profile: dict[str, Any]
    driver: RunDriver | None = None
    started: bool = False


class AgentExecutionOwner:
    """One local service family and strong ownership of its Run drivers.

    Construction and start are trusted internal capabilities, not HTTP handlers
    or credential grants. The caller owns the original store/probe/lease and may
    close them only after successful drain. No queued Run is started implicitly.
    """

    def __init__(self, scheduler: RunScheduler, runs: RunService, store: LocalArtifactStore,
                 saver: TrackedSqliteSaver, *, bindings: tuple[NativeReadBinding, ...],
                 projection_policy: ApprovalRedactionPolicy,
                 patch_binding: NativePatchBinding | None = None,
                 process_binding: NativeProcessBinding | None = None,
                 backend_factory: ExecutionBackendFactory | None = None,
                 text_bindings: tuple[NativePatchBinding, ...] = (),
                 observation_bindings: tuple[ObservationBinding, ...] = (),
                 index_runtime: LocalIndexRuntime | None = None,
                 index_build_tool: ToolRef | None = None,
                 secret_reader: Callable[[str], str] | None = None,
                 credential_store: RunCredentialStore | None = None,
                 http_transport_factory: Callable[[FrozenModelDispatchSpec], httpx.AsyncBaseTransport] | None = None,
                 model_protocol: ModelProtocol = ModelProtocol.GENERIC_V2,
                 poll_interval: float = 0.1, drain_timeout: float = 5.0,
                 telemetry: RunTelemetryObserver | None = None,
                 skill_sources: SkillCatalogSource,
                 experiences: WorkspaceExperienceSource | None = None) -> None:
        if type(model_protocol) is not ModelProtocol or model_protocol not in (ModelProtocol.GENERIC_V2, ModelProtocol.ATTEMPT_V1):
            raise ValueError("Execution owner requires an explicit supported model protocol")
        for value, minimum, maximum in ((poll_interval, 0.01, 1), (drain_timeout, 0.001, 60)):
            if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
                raise ValueError("Execution owner timing must be bounded")
        if ((secret_reader is None) == (credential_store is None)
                or secret_reader is not None and not callable(secret_reader)):
            raise TypeError("Exactly one trusted credential source is required")
        if credential_store is not None and (type(credential_store) is not RunCredentialStore
                or credential_store.scheduler is not scheduler or credential_store.intents.runs is not runs):
            raise ValueError("Credentials require the original Run and execution services")
        if (scheduler.owner is None or scheduler.owner.checkpoints is not saver
                or scheduler.activity is not None or runs.database is not scheduler.database
                or runs.health is not scheduler.health or runs.metadata.database is not scheduler.database
                or store.registry.database is not scheduler.database
                or store.catalog_registry is None
                or store.catalog_registry.database is not scheduler.database
                or store.root.resolve() != scheduler.lease.directory.resolve() / "artifacts"):
            raise ValueError("Execution owner requires the original stores, registered owner and shared health")
        if type(bindings) is not tuple or any(type(binding) is not NativeReadBinding for binding in bindings):
            raise ValueError("Only explicit immutable native read bindings are supported")
        if (type(text_bindings) is not tuple or any(type(item) is not NativePatchBinding for item in text_bindings)
                or type(observation_bindings) is not tuple
                or any(type(item) is not ObservationBinding for item in observation_bindings)
                or (text_bindings or observation_bindings) and model_protocol != ModelProtocol.ATTEMPT_V1
                or text_bindings and patch_binding is None):
            raise ValueError("Additional tools require the original logical execution owner")
        for item in text_bindings:
            if canonical_bytes(loads(item.tool)).decode() not in runs.patch_tools:
                raise ValueError("The original Run service must admit each exact text binding")
        if patch_binding is not None:
            if type(patch_binding) is not NativePatchBinding or model_protocol != ModelProtocol.ATTEMPT_V1:
                raise ValueError("An exact native patch binding requires the logical execution owner")
            if canonical_bytes(loads(patch_binding.tool)).decode() not in runs.patch_tools:
                raise ValueError("The original Run service must admit the exact native patch binding")
        if process_binding is not None:
            if type(process_binding) is not NativeProcessBinding or model_protocol != ModelProtocol.ATTEMPT_V1:
                raise ValueError("An exact native process binding requires the logical execution owner")
            if canonical_bytes(loads(process_binding.tool)).decode() not in runs.process_tools:
                raise ValueError("The original Run service must admit the exact native process binding")
        self.scheduler, self.runs, self.store, self.saver = scheduler, runs, store, saver
        self.validation_policies = WorkspaceValidationPolicies(scheduler, store)
        self._telemetry = telemetry
        self._loop = asyncio.get_running_loop()
        self._policy, self._poll, self._timeout = projection_policy, float(poll_interval), float(drain_timeout)
        self._handles: dict[str, _RunHandle] = {}
        self._closed = False
        self._cleanup: asyncio.Task[bool] | None = None
        self._process_close: asyncio.Task[None] | None = None
        self._control_tasks: set[asyncio.Task[Any]] = set()
        self._credential_store = credential_store
        self._compaction: CompactionOwnerServices | None = None
        self._bindings: dict[bytes, NativeReadBinding | NativePatchBinding | NativeProcessBinding | ObservationBinding] = {
            canonical_bytes(loads(binding.tool)): binding for binding in bindings}
        if len(self._bindings) != len(bindings):
            raise ValueError("Duplicate native read bindings")
        if patch_binding is not None:
            key = canonical_bytes(loads(patch_binding.tool))
            if key in self._bindings:
                raise ValueError("Read and patch bindings must be distinct")
            self._bindings[key] = patch_binding
        if process_binding is not None:
            key = canonical_bytes(loads(process_binding.tool))
            if key in self._bindings:
                raise ValueError("Process bindings must be distinct")
            self._bindings[key] = process_binding
        additional: tuple[NativePatchBinding | ObservationBinding, ...] = (*text_bindings, *observation_bindings)
        for extra in additional:
            key = canonical_bytes(loads(extra.tool))
            if key in self._bindings:
                raise ValueError("Native executable bindings must be distinct")
            self._bindings[key] = extra
        self._capabilities = frozenset({"workspace_read"}
            | ({"workspace_write"} if patch_binding is not None else set())
            | ({"process_execute"} if process_binding is not None else set()))
        with scheduler.health.lifecycle.operation(), ExitStack() as initialization:
            try:
                self._require_original()
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self.report_storage_fault()
                raise
            self.configurations = SqliteProviderConfigurations(scheduler.database)
            self.resolver = (None if secret_reader is None else
                PersistentCredentialResolver(self.configurations, secret_reader=secret_reader))
            metadata = runs.metadata
            process = None
            if process_binding is not None:
                if backend_factory is None:
                    raise ValueError("Process binding requires an execution backend factory")
                process = ProcessJournal(scheduler, runs, metadata, store, binding=process_binding,
                    backend_factory=backend_factory, validation=ValidationJournal(scheduler, store))
                initialization.callback(process.close)
            self.sources = ValidationAgentSources(scheduler, store, catalog=metadata,
                validation_policies=self.validation_policies, skill_sources=skill_sources, experiences=experiences)
            self.roles = RoleCandidateService(scheduler, store, context=self.sources.role_context,
                source_check=self.sources.source_check, question_source_check=self.sources.question_source_check)
            verifier = ToolCallVerifier(self.roles, self.sources.source_check)
            journal = (None if patch_binding is None else
                       PatchJournal(scheduler, runs, metadata, store, binding=patch_binding,
                           additional_bindings=text_bindings))
            from devflow.skills.tool_observation import SkillToolObservation
            def skill_factory(item: ObservationBinding) -> Callable[[GraphIdentity], ObservationHandler]:
                operation = item.reference()["tool_id"].removeprefix("native.")
                return lambda identity: SkillToolObservation(self.sources, identity, operation)

            bound_observations = tuple(replace(item, factory_for=skill_factory(item))
                if item.profile_id == "skill-tools-v1" else item for item in observation_bindings)
            observations = (None if not bound_observations else
                ObservationGateway(scheduler, runs, metadata, store, bindings=bound_observations,
                    index_runtime=index_runtime, index_build_tool=index_build_tool,
                    index_build=None if index_runtime is None else
                        LocalIndexBuildJob(index_runtime.context, service=index_runtime.service)))
            self.tools = ReadOnlyToolGateway(scheduler, runs, metadata, store, bindings=bindings,
                patch=journal, process=process, call_check=verifier, observations=observations)
            verifier.validation = ValidationToolCalls(
                WorkspaceValidationPolicyAdapter(self.validation_policies), self.tools
            )
            self.human = HumanWaitService(scheduler, store, question_source_check=self.roles.question_check)
            self.inputs = InputService(scheduler, store, self.human)
            display = ApprovalDisplayService(scheduler.database, store, store, policy=projection_policy)
            tool_cycle = ToolCycleService(scheduler, self.roles, self.tools, self.human, store,
                verifier=verifier, display=display, patch=journal)
            self.coordinator = GraphCoordinator(scheduler, self._graph, human=self.human, inputs=self.inputs,
                drain_timeout=drain_timeout,
                loop_limit_reader=self._loop_limit_reader if model_protocol == ModelProtocol.ATTEMPT_V1 else None,
                role_preparation_reader=self._role_preparation_reader if model_protocol == ModelProtocol.ATTEMPT_V1 else None)
            self.dispatch = GenericModelDispatch(self.sources, artifacts_factory=self._artifacts,
                credentials_factory=self._credentials, http_transport_factory=http_transport_factory)
            self.models = ModelGateway(scheduler.database, scheduler, store, self._model_factory,
                protocol=model_protocol, source_check=self.sources.source_check,
                tool_check=self.sources.tool_check, provider_check=self._model_check,
                checkpoint_check=self.coordinator.verify_prepared_step, clock=scheduler.clock,
                compaction_checkpoint_check=self.coordinator.verify_compaction_step,
                successor_checkpoint_check=self.coordinator.verify_successor_step,
                fallback_checkpoint_check=self.coordinator.verify_fallback_step,
                telemetry=telemetry if telemetry is not None and telemetry.enabled else None)
            self.runtime = AgentRuntimeService(scheduler, store, sources=self.sources,
                gateway=self.models, tools=tool_cycle, inputs=self.inputs,
                retry_checkpoint_check=self.coordinator.verify_model_retry,
                compaction_retry_check=lambda identity, request, step, outcome:
                    self.coordinator.verify_compaction_step(identity, request, step, outcome=outcome),
                successor_retry_check=lambda identity, link, outcome:
                    self.coordinator.verify_successor_step(identity, link, outcome=outcome),
                fallback_retry_check=lambda identity, prepared, outcome:
                    self.coordinator.verify_fallback_step(identity, prepared, outcome=outcome))
            self.activity = RunActivityService(scheduler, RunActiveTime(scheduler),
                coordinator=self.coordinator, models=self.models, tools=self.tools)
            scheduler.health.lifecycle.register_execution_owner(self)
            scheduler.health.register_fault_handler(self.stop_all)
            initialization.pop_all()

    def report_storage_fault(self) -> None:
        if self.scheduler.health.snapshot().status != "storage_fault":
            self.scheduler.health.storage_fault("EXECUTION_OWNER_STORAGE_UNAVAILABLE")

    def require_loop(self) -> None:
        if asyncio.get_running_loop() is not self._loop:
            raise AdmissionDenied("EXECUTION_OWNER_LOOP_CONFLICT")

    def _require_original(self) -> None:
        self.require_loop()
        self.scheduler.require_ready()
        self.saver.require_open()
        assert self.scheduler.owner is not None
        with self.scheduler.database.transaction() as tx:
            self.scheduler.owner.require_current(tx)

    @property
    def closed(self) -> bool:
        """Whether this owner has stopped accepting execution work."""
        return self._closed

    @property
    def has_handles(self) -> bool:
        """Whether the owner has retained any Run handles."""
        return bool(self._handles)

    @property
    def has_control_tasks(self) -> bool:
        """Whether control work is currently retained by the owner."""
        return bool(self._control_tasks)

    @property
    def credential_store(self) -> RunCredentialStore | None:
        """Credential capability bound to this execution owner."""
        return self._credential_store

    def require_original(self) -> None:
        """Validate that this is the original live execution owner."""
        self._require_original()

    def _profile(self, run_id: str) -> dict[str, Any]:
        profile = self.runs.runtime_profile(run_id)
        profile.require_current_instructions()
        value = profile.document()
        logical = self.models.protocol == ModelProtocol.ATTEMPT_V1
        versions = ({(2, LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION),
                     (3, FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)} if logical else
                    {(1, GRAPH_VERSION, STATE_SCHEMA_VERSION), (1, CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION)})
        if ((value["version"], value["graph_version"], value["state_schema_version"]) not in versions
                or not set(value["capabilities"]) <= self._capabilities):
            raise AdmissionDenied("EXECUTION_PROFILE_UNSUPPORTED")
        try:
            self.configurations.require_current(ProviderBinding(**value["provider_binding"]))
        except (ValueError, TypeError, KeyError) as error:
            raise StorageError("EXECUTION_CONFIGURATION_CORRUPT") from error
        registry = ToolRegistry(self.runs.metadata.read_artifact, self.runs.metadata.availability)
        tools = tuple(entry["tool"] for entry in value["actor_tools"])
        if tools:
            registry.require_catalog_tools(value["tool_catalog"], tools)
        for tool in tools:
            binding = self._bindings.get(canonical_bytes(tool))
            if binding is None:
                raise AdmissionDenied("EXECUTION_TOOL_BINDING_UNAVAILABLE")
            registry.register(tool)
            definition = registry.definition(tool)
            if definition["origin"] != {"kind": "native", "handler_key": binding.handler_key,
                                        "implementation_digest": binding.implementation_digest}:
                raise AdmissionDenied("EXECUTION_TOOL_BINDING_MISMATCH")
        return value

    def start(self, run_id: str) -> RunDriver:
        """Explicitly claim a queued Run once and retain partial startup on failure."""
        self.require_loop()
        with self.scheduler.health.lifecycle.operation():
            if self._closed:
                raise AdmissionDenied("EXECUTION_OWNER_CLOSED")
            try:
                self._require_original()
                handle = self._handles.get(run_id)
                if handle is None:
                    if len(self._handles) >= 64:
                        raise AdmissionDenied("EXECUTION_OWNER_CAPACITY")
                    profile = self._profile(run_id)
                    if self._credential_store is not None:
                        self._credential_store.require_available(run_id)
                    self.validation_policies.freeze_run(run_id)
                    identity = self.scheduler.schedule(run_id)
                    handle = _RunHandle(identity, profile)
                    self._handles[run_id] = handle
                    if self._telemetry is not None:
                        try:
                            self._telemetry.watch_run(run_id)
                        except Exception:
                            pass
                if handle.driver is None:
                    compaction = (CompactionRunBoundary(self.coordinator, self.runtime,
                        policy=CompactionPolicy.from_document(handle.profile["compaction_policy"]))
                        if handle.profile["version"] == 3 else None)
                    handle.driver = RunDriver(self.runtime, self.runs, self.activity, handle.identity,
                        projection_policy=self._policy, poll_interval=self._poll, drain_timeout=self._timeout,
                        compaction=compaction)
                if handle.driver.started:
                    handle.started = True
                if not handle.started:
                    if handle.driver.supervisor.started:
                        raise AdmissionDenied("EXECUTION_STARTUP_INCOMPLETE")
                    # Current revocation and bindings still apply to interrupted configuration.
                    if self._profile(run_id) != handle.profile:
                        raise AdmissionDenied("EXECUTION_PROFILE_CHANGED")
                    handle.driver.start()
                    handle.started = True
                return handle.driver
            except (RunCreationError, IdempotencyConflict):
                raise
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self.report_storage_fault()
                raise

    def start_confirmed(self, run_id: str) -> RunDriver:
        """Start only a Run bound to this original owner's native confirmation."""
        self.require_loop()
        with self.scheduler.health.lifecycle.operation():
            with self.scheduler.database.transaction() as tx:
                self.scheduler.authorize_run(tx, run_id, require_native=True)
            return self.start(run_id)

    def spawn_control(self, factory: Callable[[], Coroutine[Any, Any, _ControlResult]], *,
                      stopping: bool = False) -> asyncio.Task[_ControlResult]:
        """Retain admitted control work until its original coroutine has ended."""
        self.require_loop()
        with self.scheduler.health.lifecycle.operation():
            if self._closed and not stopping:
                raise AdmissionDenied("EXECUTION_OWNER_CLOSED")
            if len(self._control_tasks) >= 8:
                raise AdmissionDenied("EXECUTION_CONTROL_CAPACITY")

            async def execute() -> _ControlResult:
                try:
                    return await factory()
                except (RunCreationError, IdempotencyConflict):
                    raise
                except (StorageError, sqlite3.DatabaseError, ArtifactError):
                    self.report_storage_fault()
                    raise

            task = self.scheduler.health.lifecycle.spawn(execute)
            self._control_tasks.add(task)

            def finished(completed: asyncio.Task[_ControlResult]) -> None:
                self._control_tasks.discard(completed)
                if not completed.cancelled():
                    completed.exception()

            task.add_done_callback(finished)
            return task

    @property
    def projection_policy(self) -> ApprovalRedactionPolicy:
        return self._policy

    def owned_identity(self, run_id: str) -> GraphIdentity | None:
        self.require_loop()
        handle = self._handles.get(run_id)
        return handle.identity if handle is not None else None

    def control_tasks(self) -> set[asyncio.Task[Any]]:
        return set(self._control_tasks)

    def driver_tasks(self, *, include_cleanup: bool = False) -> set[asyncio.Task[Any]]:
        return {task for handle in tuple(self._handles.values()) if handle.driver is not None
                for task in handle.driver.shutdown_tasks(include_cleanup=include_cleanup)}

    def settlement_tasks(self) -> set[asyncio.Task[Any]]:
        return {task for handle in tuple(self._handles.values()) if handle.driver is not None
                for task in handle.driver.settlement_tasks()}

    def shutdown_tasks(self) -> set[asyncio.Task[Any]]:
        """Take a fresh snapshot because a draining driver can start late settlement."""
        tasks = self.driver_tasks(include_cleanup=True)
        tasks.update(self.settlement_tasks())
        tasks.update(self.control_tasks())
        tasks.update(self.models.shutdown_tasks())
        tasks.update(self.tools.shutdown_tasks())
        tasks.update(self.coordinator.shutdown_tasks())
        tasks.update(task for task in (self._cleanup, self._process_close) if task is not None)
        return tasks

    def require_control_ready(self) -> None:
        self.require_loop()
        if self._closed:
            raise AdmissionDenied("EXECUTION_OWNER_CLOSED")
        self.scheduler.require_ready()

    def require_owned(self, identity: GraphIdentity) -> None:
        self.require_loop()
        handle = self._handles.get(identity.run_id)
        if handle is None or handle.identity != identity:
            raise AdmissionDenied("EXECUTION_RUN_NOT_OWNED")

    def notify_control(self, run_id: str, *, stop: Callable[[GraphIdentity], None] | None = None) -> GraphIdentity | None:
        """Wake an existing driver and return the identity needing separate cancellation settlement."""
        self.require_loop()
        handle = self._handles.get(run_id)
        if handle is None:
            return None
        if stop is not None:
            stop(handle.identity)
        if handle.driver is not None:
            handle.driver.notify()
        if stop is not None and (handle.driver is None or not handle.driver.active):
            return handle.identity
        return None

    def get(self, run_id: str) -> RunDriver:
        self.require_loop()
        handle = self._handles.get(run_id)
        if handle is None or handle.driver is None:
            raise AdmissionDenied("EXECUTION_RUN_NOT_OWNED")
        return handle.driver

    def _compaction_services(self, handle: _RunHandle) -> CompactionOwnerServices:
        if (self.models.protocol is not ModelProtocol.ATTEMPT_V1
                or (handle.profile["version"], handle.identity.graph_version, handle.identity.state_schema_version)
                != (3, FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)):
            raise AdmissionDenied("EXECUTION_PROFILE_UNSUPPORTED")
        if self._compaction is None:
            from devflow.runtime.compaction_owner import CompactionOwnerServices
            self._compaction = CompactionOwnerServices(self.coordinator, self.runtime, self.dispatch)
        return self._compaction

    def _model_dispatch(self, request: dict[str, Any]) -> GenericModelDispatch | CompactionModelRouter:
        validate_dispatch_request(request)
        context = request["step"]["context"]
        handle = self._handles.get(context["run_id"])
        if handle is None or handle.identity.execution_epoch != context["execution_epoch"]:
            raise AdmissionDenied("EXECUTION_RUN_NOT_OWNED")
        if handle.profile["version"] == 3:
            return self._compaction_services(handle).model_router
        return self.dispatch

    def _model_factory(self, request: dict[str, Any]) -> ModelProvider:
        return self._model_dispatch(request).factory(request)

    def _model_check(self, request: dict[str, Any], provider: ModelProvider) -> None:
        self._model_dispatch(request).check(request, provider)

    def _graph(self, identity: GraphIdentity) -> DurableGraphAdapter:
        handle = self._handles.get(identity.run_id)
        if self._closed or handle is None or handle.identity != identity:
            raise AdmissionDenied("EXECUTION_RUN_NOT_OWNED")
        if identity.graph_version == FALLBACK_GRAPH_VERSION:
            compaction = self._compaction_services(handle)
            graph = compile_compaction_fallback_run_graph(self.runtime, self.saver,
                logical_runtime=self.runtime, retry_resolver=self.runtime.model_retries,
                compaction_runtime=compaction.preparation, successor_runtime=compaction.successor_preparation,
                adoption_runtime=compaction.successor_adoption, fallback_runtime=compaction.continuation,
                max_tool_calls=handle.profile["max_tool_calls"])
        elif identity.graph_version == LOGICAL_RUN_GRAPH_VERSION:
            graph = compile_logical_run_graph(self.runtime, self.saver, logical_runtime=self.runtime,
                retry_resolver=self.runtime.model_retries, max_tool_calls=handle.profile["max_tool_calls"])
        elif identity.graph_version == CONTROLLED_RUN_GRAPH_VERSION:
            graph = compile_controlled_run_graph(self.runtime, self.saver,
                retry_resolver=self.runtime.model_retries, max_tool_calls=handle.profile["max_tool_calls"])
        else:
            graph = compile_run_graph(self.runtime, self.saver, max_tool_calls=handle.profile["max_tool_calls"])
        return DurableGraphAdapter(graph, self.saver, identity)

    def _credentials(self, spec: FrozenModelDispatchSpec) -> BoundModelCredentials:
        if self._credential_store is not None:
            return self._credential_store.credentials(spec)
        value = spec.document()
        assert self.resolver is not None
        return BoundModelCredentials(ProviderBinding(**value["provider_binding"]),
                                     ModelBinding(**value["model_binding"]), self.resolver)

    def _loop_limit_reader(self, driver: GraphPort) -> StoppedModelLoopReader:
        if type(driver) is not DurableGraphAdapter or driver.saver is not self.saver:
            raise AdmissionDenied("EXECUTION_GRAPH_BINDING_MISMATCH")
        return StoppedModelLoopReader(driver)

    def _role_preparation_reader(self, driver: GraphPort) -> StoppedRolePreparationReader:
        if type(driver) is not DurableGraphAdapter or driver.saver is not self.saver:
            raise AdmissionDenied("EXECUTION_GRAPH_BINDING_MISMATCH")
        return StoppedRolePreparationReader(driver)

    def _artifacts(self, spec: FrozenModelDispatchSpec) -> RunModelArtifacts:
        run_id: str = spec.document()["run_id"]

        async def register(record: ArtifactRecord) -> None:
            if record.run_id != run_id or record.reference.classification != "restricted_raw":
                raise AdmissionDenied("MODEL_ARTIFACT_SCOPE_MISMATCH")
            try:
                with self.scheduler.database.transaction() as tx:
                    self.scheduler.lease.require_held()
                    assert self.scheduler.owner is not None
                    self.scheduler.owner.require_current(tx)
                    cast(ArtifactRegistrar, self.store.registry).register(tx, record, kind="model",
                        created_at=utc_timestamp(self.scheduler.clock()))
                    tx.commit()
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self.report_storage_fault()
                raise

        return RunModelArtifacts(run_id, reader=self.store, writer=self.store, register=register)

    def capture_idle(self) -> None:
        if self._control_tasks or (self._cleanup is not None and not self._cleanup.done()):
            raise AdmissionDenied("CAPTURE_EXECUTION_OWNER_BUSY")
        if self._process_close is not None and (not self._process_close.done()
                or self._process_close.cancelled() or self._process_close.exception() is not None):
            raise AdmissionDenied("CAPTURE_EXECUTION_OWNER_BUSY")
        for handle in tuple(self._handles.values()):
            if handle.driver is not None:
                handle.driver.capture_idle()

    def stop_all(self) -> None:
        """Seal new starts synchronously; this is not a retirement proof."""
        self._closed = True
        if self._credential_store is not None:
            self._credential_store.block()
        self.coordinator.stop_all()
        self.models.stop_all()
        self.tools.stop_all()
        for handle in tuple(self._handles.values()):
            if handle.driver is not None:
                handle.driver.notify()

    async def stop_and_drain(self, *, timeout: float = 5.0) -> bool:
        self.require_loop()
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Execution drain timeout must be in (0, 60]")
        with self.scheduler.health.lifecycle.operation():
            self.stop_all()
            if self._cleanup is None or self._cleanup.done():
                self._cleanup = self.scheduler.health.lifecycle.spawn(lambda: self._drain(float(timeout)))
            return await asyncio.shield(self._cleanup)

    async def _drain(self, timeout: float) -> bool:
        expires = self._loop.time() + timeout
        drained = True
        try:
            controls = set(self._control_tasks)
            if controls:
                _, pending = await asyncio.wait(controls, timeout=max(0.001, expires - self._loop.time()))
                for task in controls:
                    if task.done() and not task.cancelled():
                        error = task.exception()
                        if (isinstance(error, (StorageError, sqlite3.DatabaseError, ArtifactError))
                                and not isinstance(error, (RunCreationError, IdempotencyConflict))):
                            raise error
                if pending:
                    return False
            for handle in tuple(self._handles.values()):
                driver = handle.driver
                remaining = max(0.001, expires - self._loop.time())
                if driver is not None and driver.started:
                    current = await driver.stop_and_drain(timeout=remaining)
                    drained = current and drained
                elif driver is not None and driver.supervisor.started:
                    current = await driver.supervisor.stop_and_drain(timeout=remaining)
                    drained = current and drained
            if not drained and self.tools.process is None:
                return False
            with self.scheduler.database.transaction() as tx:
                self.coordinator.shutdown_check(tx)
            self.models.capture_idle()
            self.tools.capture_idle()
            # Only retired original tasks may yield their process backend to
            # close; physical cleanup does not rewrite an unknown tool result.
            if self.tools.process is not None:
                if not await self._close_process(max(0.001, expires - self._loop.time())):
                    return False
            if not drained:
                return False
            if self._credential_store is not None:
                self._credential_store._release_all()
            return True
        except (RunCreationError, IdempotencyConflict):
            raise
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self.report_storage_fault()
            raise
        except AdmissionDenied:
            return False

    async def _close_process(self, timeout: float) -> bool:
        process = self.tools.process
        assert process is not None
        prior = self._process_close
        if prior is None or (prior.done() and (prior.cancelled() or prior.exception() is not None)):
            async def close() -> None:
                worker = asyncio.create_task(asyncio.to_thread(process.close))
                while not worker.done():
                    try:
                        await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        continue
                worker.result()
            self._process_close = self.scheduler.health.lifecycle.spawn(close)
        assert self._process_close is not None
        _, pending = await asyncio.wait({self._process_close}, timeout=timeout)
        if pending or self._process_close.cancelled():
            return False
        try:
            self._process_close.result()
        except ExecutionError:
            return False
        return True

    async def release_terminal(self, run_id: str, *, timeout: float = 5.0) -> bool:
        """Release a retained slot only after terminal facts and original cleanup."""
        self.require_loop()
        with self.scheduler.health.lifecycle.operation():
            try:
                driver = self.get(run_id)
                if self.runs.get(run_id)["status"] not in _TERMINAL:
                    raise AdmissionDenied("EXECUTION_RUN_NOT_TERMINAL")
                handle = self._handles[run_id]
                if driver.started and not await driver.stop_and_drain(timeout=timeout):
                    return False
                if not driver.started and driver.supervisor.started:
                    if not await driver.supervisor.stop_and_drain(timeout=timeout):
                        return False
                if self._handles.get(run_id) is handle:
                    if self._credential_store is not None:
                        self._credential_store._release(run_id)
                    self.sources.replay.release_run(run_id)
                    del self._handles[run_id]
                return True
            except (RunCreationError, IdempotencyConflict):
                raise
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self.report_storage_fault()
                raise
