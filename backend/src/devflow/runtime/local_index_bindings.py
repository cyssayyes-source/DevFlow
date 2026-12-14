"""Trusted async index observers for the original reserved observation Gateway."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any, Literal

from contracts.validation import ContractError
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.local_index_service import LocalIndexRecord, LocalIndexService, PreparedLocalIndex
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.graph import GraphIdentity
from devflow.tools.executor import ExecutionControl
from devflow.tools.index_queries import IndexWorkspace
from devflow.tools.native_types import FileAccessGuard, NativeObservation
from devflow.tools.readonly import ReadOnlyLimits


IndexOperation = Literal["parse_symbols", "semantic_search", "build_index"]


@dataclass(frozen=True, slots=True)
class LocalIndexContext:
    """Original Run facts supplied by trusted composition, never public arguments.

    The provider must load record from that Run's committed, adopted original
    build receipt. An ArtifactRef alone is not proof of original job authority.
    """

    identity: GraphIdentity
    workspace: IndexWorkspace
    service: LocalIndexService
    authorize: Callable[[], None]
    record: LocalIndexRecord | None = None
    record_reader: Callable[[], LocalIndexRecord | None] | None = None

    def require(self, identity: GraphIdentity, workspace: WindowsWorkspace) -> None:
        if (type(self.identity) is not GraphIdentity or self.identity != identity
                or type(self.workspace) is not IndexWorkspace
                or self.workspace.root_identity != workspace.root_identity
                or not isinstance(self.service, LocalIndexService) or not callable(self.authorize)
                or self.record is not None and (type(self.record) is not LocalIndexRecord
                    or self.record.identity.run_id != identity.run_id)):
            raise AdmissionDenied("INDEX_CONTEXT_MISMATCH")
        self.authorize()

    def current_record(self) -> LocalIndexRecord | None:
        record = self.record if self.record_reader is None else self.record_reader()
        if record is not None and (type(record) is not LocalIndexRecord or record.identity.run_id != self.identity.run_id):
            raise AdmissionDenied("INDEX_CONTEXT_MISMATCH")
        return record


IndexContextProvider = Callable[[GraphIdentity], LocalIndexContext]


class LocalIndexObservation:
    """Async work remains on the original Executor task and drains T's worker.

    ObservationGateway binds its original identity with factory_for. The
    synchronous protocol fails closed, without creating an event loop.
    """

    def __init__(self, operation: IndexOperation, context: IndexContextProvider, *,
                 identity: GraphIdentity | None = None) -> None:
        if operation not in {"parse_symbols", "semantic_search"} or not callable(context):
            raise ValueError("An exact local index operation and trusted context provider are required")
        self.operation, self._context, self._identity = operation, context, identity

    def observe(self, workspace: WindowsWorkspace, arguments: dict[str, Any], *,
            access_guard: FileAccessGuard, control: ExecutionControl,
            limits: ReadOnlyLimits) -> NativeObservation:
        raise AdmissionDenied("ASYNC_OBSERVATION_REQUIRED")

    async def observe_async(self, workspace: WindowsWorkspace, arguments: dict[str, Any], *,
            access_guard: FileAccessGuard, control: ExecutionControl,
            limits: ReadOnlyLimits) -> NativeObservation:
        control.check()
        try:
            identity = self._identity
            if type(identity) is not GraphIdentity:
                raise AdmissionDenied("INDEX_CONTEXT_MISMATCH")
            context = self._context(identity)
            if type(context) is not LocalIndexContext:
                raise AdmissionDenied("INDEX_CONTEXT_MISMATCH")
            context.require(identity, workspace)
            semantic = self.operation == "semantic_search"
            record = context.current_record() if semantic else None
            if semantic and record is None:
                raise AdmissionDenied("INDEX_NOT_READY")
            tools = context.service.query_tools(identity.run_id, workspace, context.workspace,
                access_guard=access_guard, control=control,
                record=record, symbols=not semantic,
                max_total_read_bytes=min(limits.max_total_read_bytes, 64 * 1024 * 1024),
                max_result_bytes=limits.max_result_bytes)
            result = (await tools.semantic_search(arguments, control) if semantic
                else await tools.get_symbols(arguments, control))
            context.require(identity, workspace)
            control.check()
            return result
        except AdmissionDenied as error:
            raise ContractError("Original index admission is no longer available", error.code) from error


class LocalIndexBuildObservation:
    """Only the original Gateway's explicit build job branch may execute this tool."""

    def observe(self, workspace: WindowsWorkspace, arguments: dict[str, Any], *,
            access_guard: FileAccessGuard, control: ExecutionControl,
            limits: ReadOnlyLimits) -> NativeObservation:
        raise AdmissionDenied("INDEX_GATEWAY_CONTEXT_REQUIRED")

    async def observe_async(self, workspace: WindowsWorkspace, arguments: dict[str, Any], *,
            access_guard: FileAccessGuard, control: ExecutionControl,
            limits: ReadOnlyLimits) -> NativeObservation:
        raise ContractError("Original reserved build job is required", "INDEX_GATEWAY_CONTEXT_REQUIRED")


class LocalIndexBuildJob:
    """Build preparation and settlement hooks inside one original Gateway call.

    No call table, claim, commit, replay or scheduler is implemented here. Root
    retains the prepared value on its original call owner until final settlement.
    """

    def __init__(self, context: IndexContextProvider, *, service: LocalIndexService | None = None) -> None:
        if not callable(context):
            raise TypeError("A trusted original index context provider is required")
        self._context = context
        self._service = service

    async def prepare(self, identity: GraphIdentity, call_id: str, workspace: WindowsWorkspace, *,
            paths: tuple[str, ...], scope: str, access_guard: FileAccessGuard,
            control: ExecutionControl, authorize: Callable[[], None]) -> PreparedLocalIndex:
        control.check()
        context = self._context(identity)
        if type(context) is not LocalIndexContext:
            raise AdmissionDenied("INDEX_CONTEXT_MISMATCH")
        context.require(identity, workspace)
        if self._service is not None and context.service is not self._service:
            raise AdmissionDenied("INDEX_CONTEXT_MISMATCH")

        def recheck() -> None:
            context.require(identity, workspace)
            authorize()

        return await context.service.prepare_build(identity, call_id, workspace, context.workspace,
            paths=paths, scope=scope, access_guard=access_guard, control=control,
            authorize=recheck)

    def settle_in(self, tx: SqliteUnitOfWork, prepared: PreparedLocalIndex, *,
            identity: GraphIdentity, call_id: str, recheck: Callable[[SqliteUnitOfWork], None],
            created_at: str) -> LocalIndexRecord:
        if (type(prepared) is not PreparedLocalIndex or prepared.record.identity != identity
                or prepared.record.call_id != call_id):
            raise AdmissionDenied("INDEX_PREFLIGHT_REQUIRED")
        service = self._service
        if service is None:
            context = self._context(identity)
            if type(context) is not LocalIndexContext or context.identity != identity:
                raise AdmissionDenied("INDEX_CONTEXT_MISMATCH")
            service = context.service
        return service.register(tx, prepared, recheck=recheck, created_at=created_at)

    @staticmethod
    def result(prepared: PreparedLocalIndex) -> NativeObservation:
        """Original result payload to persist atomically with settle_in's artifacts."""
        if type(prepared) is not PreparedLocalIndex:
            raise AdmissionDenied("INDEX_PREFLIGHT_REQUIRED")
        return NativeObservation({"index": asdict(prepared.record)},
            {"identity": asdict(prepared.record.identity), "call_id": prepared.record.call_id,
                "coverage": "explicit-paths", "atomic_snapshot": False}, False)
