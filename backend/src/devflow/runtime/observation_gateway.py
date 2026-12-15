"""Generic observation preflight/dispatch inside the original Tool Gateway."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import PureWindowsPath
import threading
import sqlite3
from typing import Any, Literal
from typing import TYPE_CHECKING, cast

from contracts.validation import ContractError, loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite.tool_metadata import SqliteToolMetadata
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.observation_bindings import AccessGuard, AsyncObservationHandler, ObservationBinding, ObservationHandler
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactIntegrityError, ArtifactRef
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.tools.types import ArtifactRef as WireRef, ReservedInvocation, ToolRef
from devflow.runtime.runs import RunCreationError, RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.workspaces.policy import is_permitted_workspace_path
from devflow.tools.executor import ExecutionControl
from devflow.tools.native_types import NativeObservation
from devflow.tools.readonly import ReadOnlyLimits
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes

if TYPE_CHECKING:
    from devflow.infrastructure.sqlite import SqliteUnitOfWork
    from devflow.runtime.local_index_bindings import LocalIndexBuildJob
    from devflow.runtime.local_index_service import PreparedLocalIndex
    from devflow.runtime.local_index_runtime import LocalIndexRuntime


class ObservationGateway:
    """No separate execution/ledger API: only the original Gateway calls this.

    Observers receive workspace/control capabilities, never business stores.
    The owner retains this component until its original Gateway has drained.
    """

    def __init__(self, scheduler: RunScheduler, runs: RunService, metadata: SqliteToolMetadata,
                 store: LocalArtifactStore, *, bindings: tuple[ObservationBinding, ...],
                 index_build: LocalIndexBuildJob | None = None,
                 index_build_tool: ToolRef | None = None,
                 index_runtime: LocalIndexRuntime | None = None,
                 workspace_factory: Callable[[str], WindowsWorkspace] = WindowsWorkspace) -> None:
        if (type(bindings) is not tuple or not 1 <= len(bindings) <= 128
                or any(type(binding) is not ObservationBinding for binding in bindings)):
            raise ValueError("Bounded trusted observation bindings are required")
        self.scheduler, self.runs, self.metadata, self.store = scheduler, runs, metadata, store
        self._bindings = {binding.tool: binding for binding in bindings}
        if len(self._bindings) != len(bindings):
            raise ValueError("Duplicate observation bindings")
        self._workspace_factory = workspace_factory
        if (index_build is None) != (index_build_tool is None):
            raise ValueError("An exact index build binding and its original job are required together")
        self._index_build, self._index_build_tool = index_build, index_build_tool
        self._index_runtime = index_runtime
        if index_build_tool is not None:
            self._binding(index_build_tool)
        self._observers: dict[tuple[GraphIdentity, bytes], ObservationHandler | None] = {}
        self._lock = threading.RLock()

    @contextmanager
    def _source(self) -> Iterator[None]:
        try:
            yield
        except RunCreationError as error:
            if str(error) != "RUN_CONFIGURATION_UNAVAILABLE":
                self.scheduler.health.storage_fault("OBSERVATION_STORAGE_FAILED")
            raise
        except IdempotencyConflict:
            raise
        except (sqlite3.DatabaseError, StorageError, ArtifactIntegrityError):
            self.scheduler.health.storage_fault("OBSERVATION_STORAGE_FAILED")
            raise

    def accepts(self, tool: ToolRef) -> bool:
        return canonical_bytes(tool) in self._bindings

    def _binding(self, tool: ToolRef) -> ObservationBinding:
        binding = self._bindings.get(canonical_bytes(tool))
        if binding is None:
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        return binding

    def prepare(self, identity: GraphIdentity, call_id: str, tool: ToolRef, arguments: dict[str, Any], *,
                based_input_seq: int, context_revision: int, source_ref: WireRef) -> dict[str, Any]:
        with self._source():
            return self._prepare(identity, call_id, tool, arguments, based_input_seq=based_input_seq,
                context_revision=context_revision, source_ref=source_ref)

    def _prepare(self, identity: GraphIdentity, call_id: str, tool: ToolRef, arguments: dict[str, Any], *,
                 based_input_seq: int, context_revision: int, source_ref: WireRef) -> dict[str, Any]:
        binding = self._binding(tool)
        arguments = loads(canonical_bytes(arguments, 16384))
        config = self.runs.configuration(identity.run_id)
        if (config["permission_preset"] != "ask" or config["execution_policy"]["rule_version"]
                not in {"readonly-v1", "approved-patch-v1", "approved-process-v1"}):
            raise AdmissionDenied("POLICY_CHANGED")
        registry = ToolRegistry(self.metadata.read_artifact, self.metadata.availability)
        registry.register(tool)
        definition = registry.resolve(config["catalog"], tool)
        if canonical_bytes(definition) != binding.definition:
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        registry.schemas.validate(definition["input_schema"], arguments, definition["limits"]["max_argument_bytes"])
        if any(type(arguments.get(name)) is not int for name in binding.integer_fields):
            raise ContractError("Observation counters must be exact integers")
        if (binding.item_limit_field is not None
                and arguments[binding.item_limit_field] > definition["limits"]["max_items"]):
            raise AdmissionDenied("TOOL_LIMIT_EXCEEDED")
        if tool == self._index_build_tool and len(arguments["paths"]) > arguments["max_files"]:
            raise AdmissionDenied("TOOL_LIMIT_EXCEEDED")
        scope = None if binding.scope_field is None else arguments.get(binding.scope_field)
        if scope is not None and (type(scope) is not str or not is_permitted_workspace_path(scope)):
            raise AdmissionDenied("FILE_ACCESS_DENIED")
        root, data = PureWindowsPath(config["canonical_root"]), PureWindowsPath(self.scheduler.database.path.parent)
        if root == data or root in data.parents or data in root.parents:
            raise AdmissionDenied("CONTROL_DATA_WORKSPACE_OVERLAP")
        workspace = self._workspace_factory(config["canonical_root"])
        if f"{workspace.root_identity.volume}:{workspace.root_identity.file_id}" != config["root_identity"]:
            raise AdmissionDenied("WORKSPACE_IDENTITY_CHANGED")
        self.store.read_internal(ArtifactRef(**source_ref), run_id=identity.run_id)
        if source_ref["classification"] != "restricted_raw":
            raise AdmissionDenied("TOOL_SOURCE_INVALID")
        if definition["limits"]["max_result_bytes"] < 4096:
            raise AdmissionDenied("TOOL_LIMIT_EXCEEDED")
        with self.scheduler.database.transaction() as tx:
            self.scheduler.require_ready()
            self.scheduler._admit(tx, identity)
        return {"request": {"identity": asdict(identity), "call_id": call_id, "tool": tool,
            "arguments": arguments, "operation": "observe", "observation_profile": binding.profile_id,
            "based_input_seq": based_input_seq, "context_revision": context_revision,
            "source_ref": source_ref}, "definition": definition, "config": config}

    def _reserve_capacity(self, identity: GraphIdentity, tool: ToolRef) -> None:
        """Called under the original Gateway's open/retirement ownership lock."""
        # Reserve only local capacity, never dispatch. A full cache must refuse
        # before a durable reservation, rather than manufacture unknown work.
        key = (identity, self._binding(tool).tool)
        with self._lock:
            if key not in self._observers:
                if len(self._observers) >= 1024:
                    raise AdmissionDenied("EXECUTION_CAPACITY")
                self._observers[key] = None

    def _observer(self, doc: dict[str, Any], control: ExecutionControl
                  ) -> tuple[ObservationBinding, ObservationHandler, AccessGuard]:
        request, definition = doc["request"], doc["definition"]
        binding = self._binding(request["tool"])
        if (request["operation"] != "observe" or request["observation_profile"] != binding.profile_id
                or canonical_bytes(definition) != binding.definition):
            raise AdmissionDenied("EXECUTION_CAPABILITY_UNAVAILABLE")
        scope = None if binding.scope_field is None else request["arguments"][binding.scope_field]

        def guard(path: str, operation: Literal["list", "read"]) -> bool:
            control.check()
            return scope is not None and is_permitted_workspace_path(path) and (scope == "." or path == scope or path.startswith(scope + "/"))

        key = (GraphIdentity(**request["identity"]), binding.tool)
        with self._lock:
            if key not in self._observers:
                raise AdmissionDenied("TOOL_PREFLIGHT_REQUIRED")
            observer = self._observers[key]
            if observer is None:
                observer = (binding.factory() if binding.factory_for is None else
                            binding.factory_for(key[0]))
                self._observers[key] = observer
        control.check()
        return binding, observer, guard

    def observe(self, doc: dict[str, Any], workspace: WindowsWorkspace,
                control: ExecutionControl) -> NativeObservation:
        binding, observer, guard = self._observer(doc, control)
        definition = doc["definition"]
        if binding.async_dispatch:
            raise AdmissionDenied("INDEX_ASYNC_DISPATCH_REQUIRED")
        return observer.observe(workspace, doc["request"]["arguments"], access_guard=guard, control=control,
            limits=ReadOnlyLimits(max_result_bytes=min(220000, definition["limits"]["max_result_bytes"])))

    async def observe_async(self, doc: dict[str, Any], workspace: WindowsWorkspace,
                            control: ExecutionControl, *, authorize: Callable[[], None] | None = None,
                            invocation: ReservedInvocation | None = None
                            ) -> NativeObservation:
        if self._index_runtime is not None:
            if invocation is None or authorize is None:
                raise AdmissionDenied("INDEX_GATEWAY_CONTEXT_REQUIRED")
            with self._index_runtime.invocation(GraphIdentity(**doc["request"]["identity"]),
                    invocation, workspace, authorize):
                return await self._observe_async(doc, workspace, control, authorize=authorize)
        return await self._observe_async(doc, workspace, control, authorize=authorize)

    async def _observe_async(self, doc: dict[str, Any], workspace: WindowsWorkspace,
                             control: ExecutionControl, *, authorize: Callable[[], None] | None
                             ) -> NativeObservation:
        binding, observer, guard = self._observer(doc, control)
        request = doc["request"]
        if request["tool"] == self._index_build_tool:
            if self._index_build is None or authorize is None:
                raise AdmissionDenied("INDEX_GATEWAY_CONTEXT_REQUIRED")
            prepared = await self._index_build.prepare(GraphIdentity(**request["identity"]),
                request["call_id"], workspace, paths=tuple(request["arguments"]["paths"]),
                scope=request["arguments"]["scope"], access_guard=guard, control=control, authorize=authorize)
            doc["_index_prepared"] = prepared
            return self._index_build.result(prepared)
        if not binding.async_dispatch or not isinstance(observer, AsyncObservationHandler):
            raise AdmissionDenied("OBSERVATION_ASYNC_BINDING_REQUIRED")
        return await observer.observe_async(workspace, doc["request"]["arguments"],
            access_guard=guard, control=control,
            limits=ReadOnlyLimits(max_result_bytes=min(220000, doc["definition"]["limits"]["max_result_bytes"])))

    def settle_in(self, tx: SqliteUnitOfWork, doc: dict[str, Any], *,
                  recheck: Callable[[SqliteUnitOfWork], None], created_at: str) -> None:
        request = doc["request"]
        if request["tool"] != self._index_build_tool:
            return
        if self._index_build is None or "_index_prepared" not in doc:
            raise AdmissionDenied("INDEX_PREFLIGHT_REQUIRED")
        self._index_build.settle_in(tx, cast("PreparedLocalIndex", doc["_index_prepared"]),
            identity=GraphIdentity(**request["identity"]), call_id=request["call_id"],
            recheck=recheck, created_at=created_at)

    def validate_result(self, doc: dict[str, Any], observation: NativeObservation) -> None:
        binding = self._binding(doc["request"]["tool"])
        if type(observation) is not NativeObservation or type(observation.truncated) is not bool:
            raise ContractError("Invalid native observation")
        definition = binding.document()
        registry = ToolRegistry(self.metadata.read_artifact, self.metadata.availability)
        with self._source():
            registry.schemas.validate(definition["output_schema"], {"data": observation.data, "error_code": None},
                definition["limits"]["max_result_bytes"])
        canonical_bytes(observation.evidence, definition["limits"]["max_artifact_bytes"])

    def _retire(self, identity: GraphIdentity) -> None:
        """Only after the original Gateway proves strict retirement, never idle."""
        with self._lock:
            for key in tuple(self._observers):
                if key[0] == identity:
                    del self._observers[key]
