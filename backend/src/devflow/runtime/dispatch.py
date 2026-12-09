"""A single bounded graph operation, durably reserved and explicitly drained."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import sqlite3
from collections.abc import Callable, Coroutine
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol, TypeVar, cast, runtime_checkable

from contracts.validation import loads
from devflow.agent.graph_documents import encode_graph_document
from devflow.context.builder import ContextError, canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.agent import ModelOutcome, ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.compaction_boundary import CompactionCheckpointReader, StoppedCompactionResult
from devflow.runtime.ports.compaction_request import CompactionRequest
from devflow.runtime.ports.compaction_successor import CompactionSuccessor
from devflow.runtime.ports.compaction_link import (
    CompactionSuccessorCheckpointReader, PreparedCompactionLink, StoppedCompactionLink,
)
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.runtime.ports.compaction_fallback import (
    FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION, CompactionFallback, CompactionFallbackCheckpointReader,
    PreparedCompactionFallback,
)
from devflow.runtime.compaction_versions import (
    ADOPTED_SUCCESSOR_GRAPHS, COMPACTION_GRAPHS, SUCCESSOR_GRAPHS, SUCCESSOR_ROUTE_GRAPHS,
)
from devflow.runtime.ports.checkpoint_binding import CheckpointBoundGraph, CheckpointStoreBinding
from devflow.runtime.ports.graph import (
    AppliedInputs, DrainEvidence, GraphIdentity, GraphPort, GraphPosition, InputBatch,
    ResumeIntent, WaitBinding, WaitEvidence,
)
from devflow.runtime.ports.graph_boundary import StoppedBoundaryFacts, StoppedBoundaryReader
from devflow.runtime.ports.logical_model import ModelLoopLimit, ModelLoopLimitReader, StoppedModelLoopLimit
from devflow.runtime.ports.role_preparation import (
    ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION,
    RolePreparationReader, StoppedRolePreparation,
)
from devflow.runtime.ports.storage import IdempotencyConflict, StorageError
from devflow.runtime.scheduler import Operation, RunScheduler, SegmentReservation


T = TypeVar("T")


async def _join_preparation(task: asyncio.Task[T]) -> T:
    cancelled: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as error:
            cancelled = error
    result = task.result()
    if cancelled is not None:
        raise cancelled
    return result


@runtime_checkable
class _ModelCheckpointVerifier(Protocol):
    async def verify_prepared_step(self, identity: GraphIdentity, step: PreparedModelStep) -> None: ...


@runtime_checkable
class _ModelRetryCheckpointVerifier(Protocol):
    async def verify_model_retry(self, identity: GraphIdentity, step: PreparedModelStep,
                                 outcome: ModelOutcome) -> GraphPosition: ...


@runtime_checkable
class _CompletionCheckpointVerifier(Protocol):
    async def verify_completion_candidate(self, expected: GraphPosition, candidate_ref: str) -> None: ...


@runtime_checkable
class _StoppedCheckpointReader(StoppedBoundaryReader, Protocol):
    pass


@runtime_checkable
class _CompactionCheckpointReader(CompactionCheckpointReader, Protocol):
    pass


@runtime_checkable
class _SuccessorCheckpointReader(CompactionSuccessorCheckpointReader, Protocol):
    pass


@runtime_checkable
class _SuccessorAdoptionCheckpointReader(_SuccessorCheckpointReader, Protocol):
    async def verify_successor_adoption(self, identity: GraphIdentity,
                                        link: PreparedCompactionLink) -> GraphPosition: ...


@runtime_checkable
class _FallbackCheckpointReader(CompactionFallbackCheckpointReader, Protocol):
    pass


class HumanWaitLedger(Protocol):
    def check_advance(self, tx: SqliteUnitOfWork, identity: GraphIdentity, expected: GraphPosition) -> None: ...

    def pending_bindings(self, identity: GraphIdentity) -> tuple[WaitBinding, ...]: ...

    def confirm_wait(self, identity: GraphIdentity, binding: WaitBinding,
                     evidence: WaitEvidence, segment_id: str) -> None: ...

    def reserve_resume(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                       intent: ResumeIntent, expected: GraphPosition, segment_id: str) -> None: ...


class InputApplicationLedger(Protocol):
    def check_advance(self, tx: SqliteUnitOfWork, identity: GraphIdentity, expected: GraphPosition) -> None: ...

    def reserve_application(self, tx: SqliteUnitOfWork, identity: GraphIdentity, batch: InputBatch,
                            expected: GraphPosition, segment_id: str) -> None: ...

    def confirm_application(self, identity: GraphIdentity, applied: AppliedInputs, segment_id: str) -> None: ...


@dataclass
class _OwnedDriver:
    driver: GraphPort
    operation: asyncio.Future[None]
    checkpoint_id: str | None = None
    cleanup: asyncio.Task[DrainEvidence] | None = None
    proof: DrainEvidence | None = None
    segment: _OwnedSegment | None = None


@dataclass
class _OwnedSegment:
    reservation: SegmentReservation
    position_sha256: str | None = None
    drain_sha256: str | None = None
    driver_key: int | None = None
    stopped_proof: DrainEvidence | None = None
    never_dispatched: bool = False
    failure_code: str | None = None


@dataclass
class _RunOwnership:
    closed: bool = False
    drained: bool = False
    terminal_drained: bool = False
    operations: dict[asyncio.Future[None], asyncio.Task[Any]] = field(default_factory=dict)
    drivers: dict[int, _OwnedDriver] = field(default_factory=dict)
    cleanup: set[asyncio.Task[DrainEvidence]] = field(default_factory=set)
    segments: dict[str, _OwnedSegment] = field(default_factory=dict)
    stopped_drivers: int = 0
    confirmations: dict[str, tuple[tuple[WaitEvidence, ...], AppliedInputs | None]] = field(default_factory=dict)
    reader: _OwnedDriver | None = None
    reads: set[asyncio.Task[Any]] = field(default_factory=set)


class GraphCoordinator:
    """Only the composition root supplies graph factories and initial state.

    This capability is not exposed to HTTP or graph nodes. Human dispatch requires
    the business wait ledger; ordinary advance never consumes a resume intent.
    """

    def __init__(self, scheduler: RunScheduler, factory: Callable[[GraphIdentity], GraphPort], *,
                 drain_timeout: float = 10.0, human: HumanWaitLedger | None = None,
                 inputs: InputApplicationLedger | None = None,
                 loop_limit_reader: Callable[[GraphPort], ModelLoopLimitReader] | None = None,
                 role_preparation_reader: Callable[[GraphPort], RolePreparationReader] | None = None) -> None:
        if not 0 < drain_timeout <= 60:
            raise ValueError("Drain timeout must be in (0, 60]")
        self._scheduler, self._factory, self._timeout = scheduler, factory, drain_timeout
        self._human = human
        self._inputs = inputs
        self._loop_limit_reader = loop_limit_reader
        self._role_preparation_reader = role_preparation_reader
        self._cleanup: set[asyncio.Task[Any]] = set()
        self._runs: dict[GraphIdentity, _RunOwnership] = {}
        self._closed = False
        self._checkpoint_binding: CheckpointStoreBinding | None = None
        self._checkpoint_source: CheckpointBoundGraph | None = None
        self._checkpoint_unbound = False
        scheduler.health.lifecycle.register_execution_owner(self)
        scheduler.health.register_fault_handler(self.stop_all)

    def capture_idle(self) -> None:
        """Local task check only; Run evidence and the saver fence remain required."""
        if any(not task.done() for task in self._cleanup):
            raise AdmissionDenied("CAPTURE_GRAPH_BUSY")
        for identity, state in self._runs.items():
            self._compact(identity, state)
            if state.operations or state.cleanup or state.drivers or state.confirmations or state.reads:
                raise AdmissionDenied("CAPTURE_GRAPH_BUSY")

    def shutdown_check(self, tx: SqliteUnitOfWork) -> None:
        """Recheck all original local retirements, without authorizing capture or replay."""
        if not self._closed or any(not task.done() for task in self._cleanup):
            raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
        for identity in self._runs:
            self._retirement_facts(tx, identity, terminal=True)

    def capture_checkpoint_binding(self) -> CheckpointStoreBinding | None:
        """Return the actual driver's store, never a caller-supplied path."""
        if self._checkpoint_unbound:
            raise AdmissionDenied("CAPTURE_GRAPH_STORE_UNVERIFIED")
        if self._checkpoint_source is not None:
            current = self._checkpoint_source.checkpoint_store_binding()
            if current != self._checkpoint_binding:
                raise AdmissionDenied("CAPTURE_GRAPH_STORE_CHANGED")
        return self._checkpoint_binding

    async def _read_owned(self, identity: GraphIdentity, action: Callable[[], Coroutine[Any, Any, T]]) -> T:
        state = self._runs.get(identity)
        if state is None:
            raise AdmissionDenied("GRAPH_OWNER_REQUIRED")
        if state.reads:
            raise AdmissionDenied("GRAPH_OWNER_ACCESS_BUSY")

        async def run() -> T:
            try:
                return await action()
            except IdempotencyConflict:
                raise
            except (StorageError, sqlite3.DatabaseError, OSError):
                if self._scheduler.health.snapshot().status != "storage_fault":
                    self._scheduler.health.storage_fault("GRAPH_OWNER_STORAGE_FAULT")
                raise

        task = self._scheduler.health.lifecycle.spawn(run)
        state.reads.add(task)
        self._retain_cleanup(task)
        task.add_done_callback(state.reads.discard)
        return await asyncio.shield(task)

    def _owner_identity(self, connection: sqlite3.Connection, identity: GraphIdentity) -> None:
        self._scheduler._ready()
        current = connection.execute(
            "SELECT r.execution_epoch,r.worker_id,r.graph_thread_id,c.graph_version,c.state_schema_version "
            "FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,),
        ).fetchone()
        if current is None or tuple(current) != (
                identity.execution_epoch, self._scheduler.worker_id, identity.graph_thread_id,
                identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")

    def _bound_reader(self, owned: _OwnedDriver) -> None:
        if (not isinstance(owned.driver, CheckpointBoundGraph) or self._checkpoint_binding is None
                or owned.driver.checkpoint_store_binding() != self._checkpoint_binding):
            raise AdmissionDenied("GRAPH_CHECKPOINT_STORE_CHANGED")

    def _active_reader(self, identity: GraphIdentity) -> _OwnedDriver:
        state = self._runs[identity]
        if self._closed or state.closed:
            raise AdmissionDenied("GRAPH_DISPATCH_STOPPED")
        candidates = [owned for owned in state.drivers.values()
                      if not owned.operation.done() and owned.cleanup is None and owned.segment is not None]
        if len(candidates) != 1 or len(state.operations) != 1:
            raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_REQUIRED")
        owned = candidates[0]
        segment = owned.segment
        assert segment is not None
        if owned.operation not in state.operations or segment.reservation.identity != identity:
            raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_REQUIRED")
        self._bound_reader(owned)
        with self._scheduler.database.snapshot() as connection:
            self._owner_identity(connection, identity)
            row = connection.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                                     (identity.run_id,)).fetchone()
            reservation = segment.reservation
            if row is None or (row["id"], row["status"], row["execution_epoch"], row["worker_id"],
                               row["request_hash"], row["operation"]) != (
                    reservation.segment_id, "reserved", identity.execution_epoch, self._scheduler.worker_id,
                    reservation.request_hash, reservation.operation):
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_REQUIRED")
        return owned

    async def verify_prepared_step(self, identity: GraphIdentity, step: PreparedModelStep) -> None:
        """Check the unique original driver from inside its actual model request."""
        async def read() -> None:
            owned = self._active_reader(identity)
            if (not isinstance(owned.driver, _ModelCheckpointVerifier)
                    or not callable(owned.driver.verify_prepared_step)):
                raise AdmissionDenied("GRAPH_MODEL_VERIFIER_REQUIRED")
            await owned.driver.verify_prepared_step(identity, step)
            if self._active_reader(identity) is not owned:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")

        await self._read_owned(identity, read)

    async def verify_model_retry(self, identity: GraphIdentity, step: PreparedModelStep,
                                 outcome: ModelOutcome) -> GraphPosition:
        async def read() -> GraphPosition:
            owned = self._active_reader(identity)
            if (not isinstance(owned.driver, _ModelRetryCheckpointVerifier)
                    or not callable(owned.driver.verify_model_retry)):
                raise AdmissionDenied("GRAPH_RETRY_VERIFIER_REQUIRED")
            position = await owned.driver.verify_model_retry(identity, step, outcome)
            if self._active_reader(identity) is not owned:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            return position

        return await self._read_owned(identity, read)

    async def at_compaction_route(self, identity: GraphIdentity, request: ModelRoleRequest,
                                   load: Callable[[GraphPosition], T]) -> T:
        return await self._compaction_preparation(identity, request, load)

    async def verify_compaction_step(self, identity: GraphIdentity, request: CompactionRequest,
                                      step: PreparedModelStep, *, outcome: ModelOutcome | None = None
                                      ) -> GraphPosition:
        async def read() -> GraphPosition:
            if (identity.graph_version, identity.state_schema_version) not in COMPACTION_GRAPHS or request.identity != identity:
                raise AdmissionDenied("COMPACTION_GRAPH_REQUIRED")
            owned = self._active_reader(identity)
            if not isinstance(owned.driver, _CompactionCheckpointReader):
                raise AdmissionDenied("GRAPH_COMPACTION_READER_REQUIRED")
            position = await _join_preparation(asyncio.create_task(
                owned.driver.verify_compaction_step(identity, request, step, outcome=outcome)))
            if self._active_reader(identity) is not owned or position.identity != identity:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            return position

        return await self._read_owned(identity, read)

    async def at_compaction_preparation(self, identity: GraphIdentity, request: CompactionRequest,
                                         prepare: Callable[[], T]) -> T:
        return await self._compaction_preparation(identity, request, lambda _: prepare())

    async def _compaction_preparation(self, identity: GraphIdentity,
                                      request: ModelRoleRequest | CompactionRequest,
                                      operation: Callable[[GraphPosition], T]) -> T:
        """Keep the original active proof and synchronous producer under one owner."""
        async def read() -> T:
            if (identity.graph_version, identity.state_schema_version) not in COMPACTION_GRAPHS:
                raise AdmissionDenied("COMPACTION_GRAPH_REQUIRED")
            owned = self._active_reader(identity)
            if not isinstance(owned.driver, _CompactionCheckpointReader):
                raise AdmissionDenied("GRAPH_COMPACTION_READER_REQUIRED")
            driver = owned.driver

            async def verify() -> GraphPosition:
                if isinstance(request, CompactionRequest):
                    return await driver.verify_compaction_preparation(identity, request)
                return await driver.verify_compaction_route(identity, request)

            position = await _join_preparation(asyncio.create_task(verify()))
            if self._active_reader(identity) is not owned or position.identity != identity:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            result = await _join_preparation(asyncio.create_task(asyncio.to_thread(operation, position)))
            checked = await _join_preparation(asyncio.create_task(verify()))
            if self._active_reader(identity) is not owned or checked != position:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            return result

        return await self._read_owned(identity, read)

    async def at_successor_route(self, identity: GraphIdentity, request: CompactionRequest,
                                 load: Callable[[GraphPosition], T]) -> T:
        if (identity.graph_version, identity.state_schema_version) not in SUCCESSOR_ROUTE_GRAPHS:
            raise AdmissionDenied("COMPACTION_CONTINUATION_REQUIRED")
        return await self._successor_preparation(identity, request, load)

    async def at_compaction_continuation(self, identity: GraphIdentity, request: CompactionRequest,
                                         load: Callable[[GraphPosition], T]) -> T:
        """Keep the original active state12 route through evidence revalidation."""
        return await self._fallback_preparation(identity, request, load)

    async def at_fallback_preparation(self, identity: GraphIdentity, fallback: CompactionFallback,
                                      prepare: Callable[[GraphPosition], T]) -> T:
        return await self._fallback_preparation(identity, fallback, prepare)

    async def _fallback_preparation(self, identity: GraphIdentity, request: CompactionRequest | CompactionFallback,
                                    operation: Callable[[GraphPosition], T]) -> T:
        async def read() -> T:
            original = request.result.request if isinstance(request, CompactionFallback) else request
            if ((identity.graph_version, identity.state_schema_version) != (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)
                    or original.identity != identity):
                raise AdmissionDenied("COMPACTION_FALLBACK_GRAPH_REQUIRED")
            owned = self._active_reader(identity)
            if not isinstance(owned.driver, _FallbackCheckpointReader):
                raise AdmissionDenied("GRAPH_FALLBACK_READER_REQUIRED")
            driver = owned.driver

            async def verify() -> GraphPosition:
                if isinstance(request, CompactionFallback):
                    return await driver.verify_fallback_preparation(identity, request)
                return await driver.verify_compaction_continuation(identity, request)

            position = await _join_preparation(asyncio.create_task(verify()))
            if self._active_reader(identity) is not owned or position.identity != identity:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            result = await _join_preparation(asyncio.create_task(asyncio.to_thread(operation, position)))
            checked = await _join_preparation(asyncio.create_task(verify()))
            if self._active_reader(identity) is not owned or checked != position:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            return result

        return await self._read_owned(identity, read)

    async def verify_fallback_step(self, identity: GraphIdentity, prepared: PreparedCompactionFallback, *,
                                    outcome: ModelOutcome | None = None) -> GraphPosition:
        async def read() -> GraphPosition:
            if ((identity.graph_version, identity.state_schema_version) != (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION)
                    or prepared.preparation.identity != identity or prepared.fallback.result.position.identity != identity):
                raise AdmissionDenied("COMPACTION_FALLBACK_GRAPH_REQUIRED")
            owned = self._active_reader(identity)
            if not isinstance(owned.driver, _FallbackCheckpointReader):
                raise AdmissionDenied("GRAPH_FALLBACK_READER_REQUIRED")
            position = await _join_preparation(asyncio.create_task(
                owned.driver.verify_fallback_step(identity, prepared, outcome=outcome)))
            if self._active_reader(identity) is not owned or position.identity != identity:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            return position

        return await self._read_owned(identity, read)

    async def verify_successor_step(self, identity: GraphIdentity, link: PreparedCompactionLink, *,
                                    outcome: ModelOutcome | None = None) -> GraphPosition:
        """Retain the explicitly versioned request/retry proof under its original owner."""
        async def read() -> GraphPosition:
            if ((identity.graph_version, identity.state_schema_version) not in ADOPTED_SUCCESSOR_GRAPHS
                    or link.preparation.identity != identity or link.successor.compaction.identity != identity):
                raise AdmissionDenied("COMPACTION_ADOPTED_GRAPH_REQUIRED")
            owned = self._active_reader(identity)
            if not isinstance(owned.driver, _SuccessorCheckpointReader):
                raise AdmissionDenied("GRAPH_SUCCESSOR_READER_REQUIRED")
            position = await _join_preparation(asyncio.create_task(
                owned.driver.verify_successor_step(identity, link, outcome=outcome)))
            if self._active_reader(identity) is not owned or position.identity != identity:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            return position

        return await self._read_owned(identity, read)

    async def at_successor_adoption(self, identity: GraphIdentity, link: PreparedCompactionLink,
                                    check: Callable[[GraphPosition], T]) -> T:
        """Retain the original active adoption gate through its current checks."""
        async def read() -> T:
            if ((identity.graph_version, identity.state_schema_version) not in ADOPTED_SUCCESSOR_GRAPHS
                    or link.preparation.identity != identity or link.successor.compaction.identity != identity):
                raise AdmissionDenied("COMPACTION_ADOPTED_GRAPH_REQUIRED")
            owned = self._active_reader(identity)
            if not isinstance(owned.driver, _SuccessorAdoptionCheckpointReader):
                raise AdmissionDenied("GRAPH_SUCCESSOR_ADOPTION_READER_REQUIRED")
            driver = owned.driver
            position = await _join_preparation(asyncio.create_task(driver.verify_successor_adoption(identity, link)))
            if self._active_reader(identity) is not owned or position.identity != identity:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            result = await _join_preparation(asyncio.create_task(asyncio.to_thread(check, position)))
            checked = await _join_preparation(asyncio.create_task(driver.verify_successor_adoption(identity, link)))
            if self._active_reader(identity) is not owned or checked != position:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            return result

        return await self._read_owned(identity, read)

    async def at_successor_preparation(self, identity: GraphIdentity, successor: CompactionSuccessor,
                                       prepare: Callable[[GraphPosition], T]) -> T:
        return await self._successor_preparation(identity, successor, prepare)

    async def _successor_preparation(self, identity: GraphIdentity,
                                     request: CompactionRequest | CompactionSuccessor,
                                     operation: Callable[[GraphPosition], T]) -> T:
        async def read() -> T:
            if (identity.graph_version, identity.state_schema_version) not in SUCCESSOR_GRAPHS:
                raise AdmissionDenied("COMPACTION_SUCCESSOR_GRAPH_REQUIRED")
            owned = self._active_reader(identity)
            if not isinstance(owned.driver, _SuccessorCheckpointReader):
                raise AdmissionDenied("GRAPH_SUCCESSOR_READER_REQUIRED")
            driver = owned.driver

            async def verify() -> GraphPosition:
                if isinstance(request, CompactionSuccessor):
                    return await driver.verify_successor_preparation(identity, request)
                return await driver.verify_successor_route(identity, request)

            position = await _join_preparation(asyncio.create_task(verify()))
            if self._active_reader(identity) is not owned or position.identity != identity:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            result = await _join_preparation(asyncio.create_task(asyncio.to_thread(operation, position)))
            checked = await _join_preparation(asyncio.create_task(verify()))
            if self._active_reader(identity) is not owned or checked != position:
                raise AdmissionDenied("GRAPH_ACTIVE_DRIVER_CHANGED")
            return result

        return await self._read_owned(identity, read)

    def _stopped_reader(self, expected: GraphPosition) -> _OwnedDriver:
        state = self._runs[expected.identity]
        self._compact(expected.identity, state)
        owned = state.reader
        if (owned is None or owned.segment is None or not owned.operation.done()
                or owned.cleanup is None or not owned.cleanup.done()
                or not self._verified(owned.proof, expected.identity) or owned.proof is None
                or owned.proof.checkpoint_id != expected.checkpoint_id):
            raise AdmissionDenied("GRAPH_STOPPED_READER_REQUIRED")
        self._bound_reader(owned)
        with self._scheduler.database.snapshot() as connection:
            self._owner_identity(connection, expected.identity)
            self._retirement_facts(connection, expected.identity, quiescent=not state.closed,
                                   reader=asyncio.current_task())
            row = connection.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                                     (expected.identity.run_id,)).fetchone()
            if (row is None or row["id"] != owned.segment.reservation.segment_id
                    or row["status"] != "settled" or row["position"] != encode_graph_document(expected).decode()
                    or row["drain"] != encode_graph_document(owned.proof).decode()):
                raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
        return owned

    async def inspect_stopped_boundary(self, expected: GraphPosition) -> StoppedBoundaryFacts:
        async def read() -> StoppedBoundaryFacts:
            owned = self._stopped_reader(expected)
            if (not isinstance(owned.driver, _StoppedCheckpointReader)
                    or not callable(owned.driver.inspect_stopped_boundary)):
                raise AdmissionDenied("GRAPH_BOUNDARY_READER_REQUIRED")
            result = await owned.driver.inspect_stopped_boundary(expected)
            if self._stopped_reader(expected) is not owned or type(result) is not StoppedBoundaryFacts or result.position != expected:
                raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
            return result

        return await self._read_owned(expected.identity, read)

    async def _compaction_result(self, expected: GraphPosition) -> tuple[_OwnedDriver, StoppedCompactionResult]:
        identity = expected.identity
        if (identity.graph_version, identity.state_schema_version) not in COMPACTION_GRAPHS:
            raise AdmissionDenied("COMPACTION_GRAPH_REQUIRED")
        owned = self._stopped_reader(expected)
        if not isinstance(owned.driver, _CompactionCheckpointReader):
            raise AdmissionDenied("GRAPH_COMPACTION_READER_REQUIRED")
        result = await _join_preparation(asyncio.create_task(owned.driver.inspect_compaction_result(expected)))
        if (self._stopped_reader(expected) is not owned or type(result) is not StoppedCompactionResult
                or result.position != expected or result.origin.identity != identity
                or result.request.identity != identity or result.preparation.identity != identity
                or result.preparation.request != result.request.summary_request):
            raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
        return owned, result

    async def inspect_compaction_result(self, expected: GraphPosition) -> StoppedCompactionResult:
        async def read() -> StoppedCompactionResult:
            _, result = await self._compaction_result(expected)
            return result

        return await self._read_owned(expected.identity, read)

    async def at_compaction_result(self, expected: GraphPosition,
                                    inspect: Callable[[StoppedCompactionResult], T]) -> T:
        """Retain the original stopped proof and reader while inspecting output bytes."""
        async def read() -> T:
            owned, original = await self._compaction_result(expected)
            result = await _join_preparation(asyncio.create_task(asyncio.to_thread(inspect, original)))
            current, checked = await self._compaction_result(expected)
            if current is not owned or checked != original:
                raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
            return result

        return await self._read_owned(expected.identity, read)

    async def at_successor_link(self, expected: GraphPosition,
                                adopt: Callable[[StoppedCompactionLink,
                                    Callable[[SqliteUnitOfWork], dict[str, Any]]], T]) -> T:
        """Keep the original stopped reader and final transaction check in scope."""
        async def read() -> T:
            identity = expected.identity
            if (identity.graph_version, identity.state_schema_version) not in SUCCESSOR_GRAPHS:
                raise AdmissionDenied("COMPACTION_SUCCESSOR_GRAPH_REQUIRED")
            owned = self._stopped_reader(expected)
            if not isinstance(owned.driver, _SuccessorCheckpointReader):
                raise AdmissionDenied("GRAPH_SUCCESSOR_READER_REQUIRED")
            driver = owned.driver
            original = await _join_preparation(asyncio.create_task(driver.inspect_compaction_link(expected)))
            if (type(original) is not StoppedCompactionLink or original.position != expected
                    or original.origin.identity != identity or original.link.preparation.identity != identity
                    or original.link.successor.compaction.identity != identity
                    or self._stopped_reader(expected) is not owned):
                raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
            reader = asyncio.current_task()
            assert reader is not None and owned.segment is not None and owned.proof is not None
            segment_id = owned.segment.reservation.segment_id
            active = True

            def check(tx: SqliteUnitOfWork) -> dict[str, Any]:
                state = self._runs[identity]
                if (not active or reader.done() or reader not in state.reads or state.reader is not owned):
                    raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
                self._scheduler._ready()
                self._scheduler._admit(tx, identity)
                retirement = self._retirement_facts(tx, identity, quiescent=True, reader=reader)
                row = tx.execute("SELECT id,position,drain FROM graph_segments WHERE run_id=? "
                    "ORDER BY rowid DESC LIMIT 1", (identity.run_id,)).fetchone()
                if (row is None or row["id"] != segment_id
                        or row["position"] != encode_graph_document(expected).decode()
                        or row["drain"] != encode_graph_document(owned.proof).decode()
                        or not retirement["segments"] or retirement["segments"][-1]["segment_id"] != segment_id):
                    raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
                return cast(dict[str, Any], retirement["segments"][-1])

            try:
                result = await _join_preparation(asyncio.create_task(asyncio.to_thread(adopt, original, check)))
                checked = await _join_preparation(asyncio.create_task(driver.inspect_compaction_link(expected)))
                if self._stopped_reader(expected) is not owned or checked != original:
                    raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
                return result
            finally:
                active = False

        return await self._read_owned(expected.identity, read)

    async def verify_completion_candidate(self, expected: GraphPosition, candidate_ref: str) -> None:
        async def read() -> None:
            owned = self._stopped_reader(expected)
            if (not isinstance(owned.driver, _CompletionCheckpointVerifier)
                    or not callable(owned.driver.verify_completion_candidate)):
                raise AdmissionDenied("GRAPH_COMPLETION_VERIFIER_REQUIRED")
            await owned.driver.verify_completion_candidate(expected, candidate_ref)
            if self._stopped_reader(expected) is not owned:
                raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")

        await self._read_owned(expected.identity, read)

    async def inspect_model_loop_limit(self, expected: GraphPosition) -> StoppedModelLoopLimit:
        """Composition binds the narrow reader to this original stopped driver."""
        async def read() -> StoppedModelLoopLimit:
            owned = self._stopped_reader(expected)
            if ((expected.identity.graph_version, expected.identity.state_schema_version) == (
                    ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION)
                    and expected.next_nodes == ("compaction_limit",)):
                _, compaction = await self._compaction_result(expected)
                if (not isinstance(compaction.preparation, ModelLoopLimit)
                        or compaction.outcome is not None or compaction.retry_resolution is not None
                        or len(expected.tasks) != 1):
                    raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
                result = StoppedModelLoopLimit(expected, expected.tasks[0], compaction.preparation)
            else:
                if self._loop_limit_reader is None:
                    raise AdmissionDenied("GRAPH_LOOP_LIMIT_READER_REQUIRED")
                result = await self._loop_limit_reader(owned.driver).inspect_model_loop_limit(expected)
            if (self._stopped_reader(expected) is not owned or type(result) is not StoppedModelLoopLimit
                    or result.position != expected or expected.tasks != (result.task,)
                    or result.limit.identity != expected.identity):
                raise AdmissionDenied("GRAPH_STOPPED_READER_CHANGED")
            return result

        return await self._read_owned(expected.identity, read)

    async def _role_preparation(self, expected: GraphPosition) -> tuple[_OwnedDriver, StoppedRolePreparation]:
        identity = expected.identity
        if self._closed or self._runs[identity].closed:
            raise AdmissionDenied("GRAPH_DISPATCH_STOPPED")
        if ((identity.graph_version, identity.state_schema_version) not in {
                (ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION),
                *COMPACTION_GRAPHS}
                or self._role_preparation_reader is None):
            raise AdmissionDenied("GRAPH_ROLE_PREPARATION_READER_REQUIRED")
        owned = self._stopped_reader(expected)
        reading = asyncio.create_task(self._role_preparation_reader(owned.driver).inspect_role_preparation(expected))
        facts = await _join_preparation(reading)
        if (self._closed or self._runs[identity].closed):
            raise AdmissionDenied("GRAPH_DISPATCH_STOPPED")
        if (self._stopped_reader(expected) is not owned or type(facts) is not StoppedRolePreparation
                or facts.position != expected or facts.origin.identity != identity):
            raise AdmissionDenied("GRAPH_ROLE_PREPARATION_CHANGED")
        assert owned.segment is not None
        with self._scheduler.database.transaction() as tx:
            self._scheduler._ready()
            self._scheduler._admit(tx, identity)
            segment = tx.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                                 (identity.run_id,)).fetchone()
            command = {"expected": loads(encode_graph_document(facts.origin))}
            if (segment is None or segment["id"] != owned.segment.reservation.segment_id
                    or segment["operation"] != "advance" or segment["status"] != "settled"
                    or segment["request"] != canonical_bytes(command).decode()
                    or segment["request_hash"] != request_digest({"operation": "advance", "identity": asdict(identity),
                                                                 "request": command})
                    or segment["position"] != encode_graph_document(expected).decode()):
                raise AdmissionDenied("GRAPH_ROLE_PREPARATION_CHANGED")
            role = tx.execute("SELECT * FROM agent_role_requests WHERE id=? AND run_id=?",
                              (facts.request.request_id, identity.run_id)).fetchone()
            if role is None or (
                    role["identity"], role["origin"], role["role"], role["purpose_ref"],
                    role["plan_step_id"], role["based_input_seq"], role["context_revision"]) != (
                    canonical_bytes(asdict(identity)).decode(), encode_graph_document(facts.origin).decode(),
                    facts.request.role, facts.trigger_ref, facts.step_id, facts.applied_input_seq, facts.context_revision
                    ) or facts.request.purpose_ref != facts.trigger_ref:
                raise AdmissionDenied("GRAPH_ROLE_REQUEST_MISMATCH")
            run = tx.execute("SELECT received_input_seq,applied_input_seq,context_revision FROM runs WHERE id=?",
                             (identity.run_id,)).fetchone()
            if run is None or tuple(run) != (facts.applied_input_seq, facts.applied_input_seq, facts.context_revision):
                raise AdmissionDenied("GRAPH_ROLE_CONTEXT_CHANGED")
            if tx.execute("SELECT 1 FROM model_steps WHERE run_id=? AND request_id=?",
                          (identity.run_id, facts.request.request_id)).fetchone():
                raise AdmissionDenied("GRAPH_ROLE_MODEL_ALREADY_PREPARED")
        return owned, facts

    async def prepare_at_role_boundary(self, expected: GraphPosition,
                                       prepare: Callable[[StoppedRolePreparation], T]) -> T:
        """Hold the original graph owner across a trusted synchronous producer.

        The callback receives checked facts, not a reusable execution permit.
        Its worker is joined even if the owning read task is repeatedly cancelled.
        """
        async def read() -> T:
            owned, facts = await self._role_preparation(expected)
            worker = asyncio.create_task(asyncio.to_thread(prepare, facts))
            result = await _join_preparation(worker)
            current, checked = await self._role_preparation(expected)
            if current is not owned or checked != facts:
                raise AdmissionDenied("GRAPH_ROLE_PREPARATION_CHANGED")
            return result

        return await self._read_owned(expected.identity, read)

    def stop_all(self) -> None:
        self._closed = True
        for state in tuple(self._runs.values()):
            state.closed = True

    def signal_stop(self, identity: GraphIdentity) -> None:
        """Close local dispatch even when persisting cancellation is unavailable."""
        self._runs.setdefault(identity, _RunOwnership()).closed = True

    @staticmethod
    def _verified(drain: DrainEvidence | None, identity: GraphIdentity) -> bool:
        return (drain is not None and drain.identity == identity
                and drain.driver_stopped is True and drain.writers_stopped is True
                and drain.pending_writes == 0 and drain.write_failures == 0)

    def _compact(self, identity: GraphIdentity, state: _RunOwnership) -> None:
        for key, owned in tuple(state.drivers.items()):
            if (owned.operation.done() and owned.cleanup is not None and owned.cleanup.done()
                    and self._verified(owned.proof, identity) and owned.proof is not None
                    and owned.proof.checkpoint_id == owned.checkpoint_id):
                del state.drivers[key]
                state.stopped_drivers += 1
                if owned.segment is not None:
                    owned.segment.stopped_proof = owned.proof

    def _driver(self, identity: GraphIdentity, operation: asyncio.Future[None],
                segment: _OwnedSegment | None = None) -> _OwnedDriver:
        driver = self._factory(identity)
        owned = _OwnedDriver(driver, operation, segment=segment)
        self._runs[identity].drivers[id(owned)] = owned
        if segment is not None:
            segment.driver_key = id(owned)
        try:
            if isinstance(driver, CheckpointBoundGraph):
                binding = driver.checkpoint_store_binding()
                if self._checkpoint_binding is not None and binding != self._checkpoint_binding:
                    raise AdmissionDenied("GRAPH_CHECKPOINT_STORE_CHANGED")
                self._checkpoint_binding, self._checkpoint_source = binding, driver
            else:
                self._checkpoint_unbound = True
        except BaseException:
            self._checkpoint_unbound = True
            self._stop(identity, owned, self._timeout)
            raise
        return owned

    def _stop(self, identity: GraphIdentity, owned: _OwnedDriver, timeout: float) -> asyncio.Task[DrainEvidence]:
        if owned.cleanup is not None and not owned.cleanup.done():
            return owned.cleanup
        state = self._runs[identity]
        owned.proof = None

        async def stop() -> DrainEvidence:
            drain = await owned.driver.stop_and_drain(timeout=timeout)
            owned.proof = drain
            return drain

        task = asyncio.create_task(stop())
        owned.cleanup = task
        state.cleanup.add(task)
        self._retain_cleanup(task)
        task.add_done_callback(state.cleanup.discard)
        return task

    async def drain_run(self, identity: GraphIdentity, timeout: float = 5.0) -> bool:
        """Join only original work; a timeout keeps its objects available for retry."""
        return await self._drain(identity, timeout, terminal=False)

    async def drain_for_termination(self, identity: GraphIdentity, timeout: float = 5.0) -> bool:
        """Prove original writers stopped without asserting a successful graph step."""
        return await self._drain(identity, timeout, terminal=True)

    async def _drain(self, identity: GraphIdentity, timeout: float, *, terminal: bool) -> bool:
        if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Drain timeout must be finite and nonnegative")
        state = self._runs.get(identity)
        if state is None or not state.closed:
            return False
        if terminal:
            state.terminal_drained = False
        else:
            state.drained = False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        attempted: set[int] = set()
        while True:
            self._compact(identity, state)
            pending: set[asyncio.Future[Any]] = set(state.operations) | set(state.cleanup) | set(state.reads)
            for key, owned in tuple(state.drivers.items()):
                if owned.cleanup is None or owned.cleanup.done():
                    if key in attempted:
                        continue
                    attempted.add(key)
                pending.add(self._stop(identity, owned, max(0.0, deadline - loop.time())))
            if pending:
                _, unfinished = await asyncio.wait(pending, timeout=max(0.0, deadline - loop.time()))
                if unfinished:
                    return False
            self._compact(identity, state)
            stopped = not state.drivers or (terminal and all(
                owned.operation.done() and owned.cleanup is not None and owned.cleanup.done()
                and self._verified(owned.proof, identity) for owned in state.drivers.values()))
            if not state.operations and not state.cleanup and not state.reads and stopped:
                # Unknown segments remain unsafe even if their local driver stopped.
                if not terminal and any(item.drain_sha256 is None for item in state.segments.values()):
                    return False
                if terminal:
                    state.terminal_drained = True
                else:
                    state.drained = True
                try:
                    with self._scheduler.database.snapshot() as connection:
                        self._retirement_facts(connection, identity, terminal=terminal)
                        if terminal and not state.drivers and all(
                                item.drain_sha256 is not None for item in state.segments.values()):
                            state.drained = True
                            self._retirement_facts(connection, identity)
                except AdmissionDenied:
                    state.drained = state.terminal_drained = False
                    return False
                except BaseException:
                    state.drained = state.terminal_drained = False
                    raise
                return True
            if loop.time() >= deadline or (not state.operations and not state.cleanup
                    and all(key in attempted for key in state.drivers)):
                return False

    def retirement_check(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        """Recheck local retirement and exact persisted evidence in the caller's UoW."""
        return self._retirement_facts(tx, identity)

    async def wait_quiescent(self, identity: GraphIdentity, timeout: float = 5.0) -> bool:
        """Wait for original bounded operations without stopping or dispatching work."""
        if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Quiescence timeout must be finite and nonnegative")
        state = self._runs.setdefault(identity, _RunOwnership())
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            if self._closed or state.closed:
                return False
            pending = set(state.operations) | set(state.cleanup) | set(state.reads)
            if not pending:
                break
            _, unfinished = await asyncio.wait(pending, timeout=max(0.0, deadline - asyncio.get_running_loop().time()))
            if unfinished:
                return False
        self._compact(identity, state)
        try:
            with self._scheduler.database.snapshot() as connection:
                self._retirement_facts(connection, identity, quiescent=True)
        except AdmissionDenied:
            return False
        return True

    def quiescence_check(self, tx: SqliteUnitOfWork | sqlite3.Connection, identity: GraphIdentity) -> dict[str, Any]:
        return self._retirement_facts(tx, identity, quiescent=True)

    def terminal_retirement_check(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        """Terminal-only evidence does not authorize replay or relabel unknown segments."""
        return self._retirement_facts(tx, identity, terminal=True)

    def failure_origin(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, str]:
        """Only an error caught from this owner's original operation is a cause."""
        state = self._runs.get(identity)
        if state is not None:
            for owned in state.segments.values():
                reservation = owned.reservation
                if owned.failure_code != "CONTEXT_LIMIT_EXCEEDED" or owned.driver_key is None:
                    continue
                row = tx.execute("SELECT * FROM graph_segments WHERE id=?", (reservation.segment_id,)).fetchone()
                if row is not None and row["status"] == "unknown" and (
                    row["run_id"], row["execution_epoch"], row["worker_id"], row["request_hash"], row["operation"]
                ) == (identity.run_id, identity.execution_epoch, self._scheduler.worker_id,
                      reservation.request_hash, reservation.operation):
                    return {"segment_id": reservation.segment_id, "request_hash": reservation.request_hash,
                            "error_code": owned.failure_code}
        raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")

    def _retirement_facts(self, tx: SqliteUnitOfWork | sqlite3.Connection,
                           identity: GraphIdentity, *, terminal: bool = False, quiescent: bool = False,
                           reader: asyncio.Task[Any] | None = None) -> dict[str, Any]:
        state = self._runs.get(identity)
        if quiescent and (self._closed or state is None or state.closed or state.confirmations):
            raise AdmissionDenied("GRAPH_QUIESCENCE_UNVERIFIED")
        if (state is None or (not quiescent and (
                not state.closed or not (state.terminal_drained if terminal else state.drained)))
                or state.operations or state.cleanup or any(task is not reader for task in state.reads)
                or (state.drivers and not terminal)):
            raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
        if terminal and any(not owned.operation.done() or owned.cleanup is None or not owned.cleanup.done()
                            or not self._verified(owned.proof, identity) for owned in state.drivers.values()):
            raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
        self._scheduler.lease.require_held()
        current = tx.execute(
            "SELECT r.execution_epoch,r.worker_id,r.graph_thread_id,c.graph_version,c.state_schema_version "
            "FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,),
        ).fetchone()
        if current is None or tuple(current) != (
            identity.execution_epoch, self._scheduler.worker_id, identity.graph_thread_id,
            identity.graph_version, identity.state_schema_version,
        ):
            raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
        rows = tx.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid", (identity.run_id,)).fetchall()
        if len(rows) != len(state.segments):
            raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
        facts = []
        for row in rows:
            owned = state.segments.get(row["id"])
            if owned is None or row["status"] not in ({"settled", "unknown"} if terminal else {"settled"}):
                raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
            reservation = owned.reservation
            if (reservation.identity != identity or row["execution_epoch"] != identity.execution_epoch
                    or row["worker_id"] != reservation.worker_id or reservation.worker_id != self._scheduler.worker_id
                    or row["operation"] != reservation.operation or row["request_hash"] != reservation.request_hash):
                raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
            if row["status"] == "unknown":
                driver = state.drivers.get(owned.driver_key) if owned.driver_key is not None else None
                proof = owned.stopped_proof if driver is None else driver.proof
                if (not owned.never_dispatched and not self._verified(proof, identity)) or (
                        owned.never_dispatched and owned.driver_key is not None):
                    raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
                facts.append({"segment_id": row["id"], "operation": reservation.operation,
                    "request_hash": reservation.request_hash, "status": "unknown", "error_code": row["error_code"],
                    "failure_code": owned.failure_code, "never_dispatched": owned.never_dispatched,
                    "drain": None if proof is None else loads(encode_graph_document(proof))})
                continue
            if (row["position"] is None or row["drain"] is None
                    or hashlib.sha256(row["position"].encode("utf-8")).hexdigest() != owned.position_sha256
                    or hashlib.sha256(row["drain"].encode("utf-8")).hexdigest() != owned.drain_sha256):
                raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
            facts.append({"segment_id": row["id"], "operation": reservation.operation,
                          "request_hash": reservation.request_hash, "position_sha256": owned.position_sha256,
                          "drain_sha256": owned.drain_sha256})
        result = {"identity": asdict(identity), "worker_id": self._scheduler.worker_id,
                  "stopped_drivers": state.stopped_drivers + (len(state.drivers) if terminal else 0), "segments": facts}
        if terminal:
            result["mode"] = "terminal_only"
        return result

    def confirm_retired(self, identity: GraphIdentity) -> None:
        """Finish captured business confirmations without another graph operation."""
        with self._scheduler.health.lifecycle.operation():
            with self._scheduler.database.transaction() as tx:
                self.retirement_check(tx, identity)
            self._confirm_captured(identity)

    def confirm_for_termination(self, identity: GraphIdentity) -> None:
        """Only confirm receipts captured from successfully settled operations."""
        with self._scheduler.health.lifecycle.operation():
            with self._scheduler.database.transaction() as tx:
                self.terminal_retirement_check(tx, identity)
            self._confirm_captured(identity)

    def _confirm_captured(self, identity: GraphIdentity) -> None:
        state = self._runs[identity]
        for segment_id, (waits, applied) in tuple(state.confirmations.items()):
            self._confirm_waits(identity, segment_id, waits)
            if applied is not None:
                if self._inputs is None:
                    raise AdmissionDenied("INPUT_CONFIRMATION_REQUIRED")
                self._inputs.confirm_application(identity, applied, segment_id)
            del state.confirmations[segment_id]

    def record_terminal_retirement(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                                   evidence_ref: str, result_message_id: str, now: str) -> None:
        """Caller commits the formal failed/cancelled result in this same transaction."""
        facts = self.terminal_retirement_check(tx, identity)
        for segment in facts["segments"]:
            if segment.get("status") != "unknown":
                continue
            tx.execute("INSERT INTO graph_terminal_retirements "
                "(segment_id,run_id,execution_epoch,worker_id,request_hash,evidence_ref,result_message_id,proof,recorded_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)", (segment["segment_id"], identity.run_id, identity.execution_epoch,
                facts["worker_id"], segment["request_hash"], evidence_ref, result_message_id,
                json.dumps(segment, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False), now))

    def _retain_cleanup(self, task: asyncio.Task[Any]) -> None:
        self._cleanup.add(task)

        def finished(done: asyncio.Task[Any]) -> None:
            self._cleanup.discard(done)
            if not done.cancelled():
                done.exception()

        task.add_done_callback(finished)

    async def drain_cleanup(self) -> bool:
        """Shutdown must also await cleanup left behind by repeated cancellation."""
        tasks = tuple(self._cleanup)
        if tasks:
            await asyncio.gather(*(asyncio.shield(task) for task in tasks), return_exceptions=True)
        return not self._cleanup

    async def start(self, identity: GraphIdentity, segment_id: str, initial: dict[str, Any]) -> GraphPosition:
        initial = loads(json.dumps(initial, ensure_ascii=False, allow_nan=False))
        if initial.get("identity") != asdict(identity):
            raise AdmissionDenied("GRAPH_IDENTITY_CONFLICT")
        return await self._execute(identity, segment_id, initial=initial)

    async def advance(self, expected: GraphPosition, segment_id: str) -> GraphPosition:
        if expected.kind != "boundary" or expected.waits:
            raise AdmissionDenied("WAIT_OR_COMPLETION_USE_CASE_REQUIRED")
        return await self._execute(expected.identity, segment_id, expected=expected)

    async def resume(self, expected: GraphPosition, segment_id: str, intent: ResumeIntent) -> GraphPosition:
        if self._human is None:
            raise AdmissionDenied("WAIT_LEDGER_REQUIRED")
        if expected.kind != "human_wait" or expected.waits != (intent.target,):
            raise AdmissionDenied("WAIT_POSITION_CONFLICT")
        return await self._execute(expected.identity, segment_id, expected=expected, intent=intent)

    async def apply_inputs(self, expected: GraphPosition, segment_id: str, batch: InputBatch) -> GraphPosition:
        if self._inputs is None:
            raise AdmissionDenied("INPUT_LEDGER_REQUIRED")
        if expected.kind != "boundary" or expected.waits or expected.next_nodes != ("input_sync",):
            raise AdmissionDenied("INPUT_POSITION_CONFLICT")
        return await self._execute(expected.identity, segment_id, expected=expected, batch=batch)

    async def _wait_evidence(self, driver: GraphPort, identity: GraphIdentity) -> tuple[WaitEvidence, ...]:
        if self._human is None:
            return ()
        return tuple([await driver.inspect_wait(binding) for binding in self._human.pending_bindings(identity)])

    def _confirm_waits(self, identity: GraphIdentity, segment_id: str, evidence: tuple[WaitEvidence, ...]) -> None:
        if self._human is not None:
            for item in evidence:
                self._human.confirm_wait(identity, item.binding, item, segment_id)

    async def _reconcile_waits(self, position: GraphPosition, segment_id: str,
                               operation: asyncio.Future[None]) -> None:
        if self._human is None or not self._human.pending_bindings(position.identity):
            return
        owned = self._driver(position.identity, operation)
        owned.checkpoint_id = position.checkpoint_id
        driver = owned.driver
        try:
            if await driver.inspect() != position:
                raise AdmissionDenied("GRAPH_POSITION_CONFLICT")
            evidence = await self._wait_evidence(driver, position.identity)
        finally:
            drain = await asyncio.shield(self._stop(position.identity, owned, self._timeout))
        if (drain.identity != position.identity or drain.checkpoint_id != position.checkpoint_id
                or not drain.driver_stopped or not drain.writers_stopped
                or drain.pending_writes != 0 or drain.write_failures != 0):
            raise AdmissionDenied("GRAPH_DRAIN_UNVERIFIED")
        self._confirm_waits(position.identity, segment_id, evidence)

    async def _execute(self, identity: GraphIdentity, segment_id: str, *, initial: dict[str, Any] | None = None,
                       expected: GraphPosition | None = None, intent: ResumeIntent | None = None,
                       batch: InputBatch | None = None) -> GraphPosition:
        with self._scheduler.health.lifecycle.operation():
            return await self._execute_scoped(identity, segment_id, initial=initial, expected=expected, intent=intent, batch=batch)

    async def _execute_scoped(self, identity: GraphIdentity, segment_id: str, *, initial: dict[str, Any] | None,
                              expected: GraphPosition | None, intent: ResumeIntent | None,
                              batch: InputBatch | None) -> GraphPosition:
        state = self._runs.setdefault(identity, _RunOwnership())
        if self._closed or state.closed:
            raise AdmissionDenied("GRAPH_DISPATCH_STOPPED")
        if state.reads:
            raise AdmissionDenied("GRAPH_OWNER_ACCESS_BUSY")
        state.drained = False
        state.terminal_drained = False
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("Graph coordination requires an asyncio task")
        operation = asyncio.get_running_loop().create_future()
        state.operations[operation] = task
        try:
            position = await self._execute_operation(identity, segment_id, operation, initial=initial,
                                                     expected=expected, intent=intent, batch=batch)
        finally:
            operation.set_result(None)
            state.operations.pop(operation)
            self._compact(identity, state)
        if self._scheduler.activity is not None:
            self._scheduler.activity.confirm_human_wait(position)
        return position

    async def _execute_operation(self, identity: GraphIdentity, segment_id: str,
                                 coordination: asyncio.Future[None], *, initial: dict[str, Any] | None,
                                 expected: GraphPosition | None, intent: ResumeIntent | None,
                                 batch: InputBatch | None) -> GraphPosition:
        state = self._runs[identity]
        operation: Operation = ("start" if initial is not None else "resume" if intent is not None
                                else "apply_inputs" if batch is not None else "advance")
        request = {"initial": initial} if initial is not None else {"expected": loads(encode_graph_document(expected))}
        if intent is not None:
            request["intent"] = loads(encode_graph_document(intent))
        if batch is not None:
            request["batch"] = loads(encode_graph_document(batch))
        known = self._scheduler.completed(identity, segment_id=segment_id, operation=operation, request=request)
        if known is not None:
            await self._reconcile_waits(known, segment_id, coordination)
            if batch is not None:
                assert self._inputs is not None
                self._inputs.confirm_application(identity, AppliedInputs(batch, known), segment_id)
            return known

        def check(tx: SqliteUnitOfWork) -> None:
            assert expected is not None
            if intent is not None:
                assert self._human is not None
                self._human.reserve_resume(tx, identity, intent, expected, segment_id)
            elif self._human is not None:
                self._human.check_advance(tx, identity, expected)
            if batch is not None:
                assert self._inputs is not None
                self._inputs.reserve_application(tx, identity, batch, expected, segment_id)
            elif self._inputs is not None:
                self._inputs.check_advance(tx, identity, expected)

        if self._closed or state.closed:
            raise AdmissionDenied("GRAPH_DISPATCH_STOPPED")
        reservation = self._scheduler.reserve(identity, segment_id=segment_id, operation=operation, request=request,
                                              reservation_check=check if expected is not None and (
                                                  self._human is not None or self._inputs is not None) else None)
        segment = _OwnedSegment(reservation)
        state.segments[segment_id] = segment
        owned: _OwnedDriver | None = None
        try:
            if self._closed or state.closed:
                segment.never_dispatched = True
                raise AdmissionDenied("GRAPH_DISPATCH_STOPPED")
            owned = self._driver(identity, coordination, segment)
            driver = owned.driver
            self._scheduler._ready()
            if initial is not None:
                position = await driver.start(initial)
            else:
                assert expected is not None
                current = await driver.inspect()
                if current != expected:
                    raise AdmissionDenied("GRAPH_POSITION_CONFLICT")
                if batch is not None:
                    applied = await driver.apply_inputs(expected, batch)
                    if applied.batch != batch or applied.checkpoint_saved is not True:
                        raise AdmissionDenied("INPUT_CHECKPOINT_UNVERIFIED")
                    position = applied.position
                else:
                    position = await driver.resume(expected, intent) if intent is not None else await driver.advance(expected)
            owned.checkpoint_id = position.checkpoint_id
            owned.proof = None
            evidence = await self._wait_evidence(driver, identity)
            drain = await asyncio.shield(self._stop(identity, owned, self._timeout))
            self._scheduler.settle(reservation, position, drain)
            segment.position_sha256 = hashlib.sha256(encode_graph_document(position)).hexdigest()
            segment.drain_sha256 = hashlib.sha256(encode_graph_document(drain)).hexdigest()
            state.reader = owned
        except BaseException as error:
            if isinstance(error, ContextError) and error.code == "CONTEXT_LIMIT_EXCEEDED":
                segment.failure_code = error.code
            # Shield cleanup from the caller's cancellation. A further cancellation
            # still leaves an unknown durable reservation retaining its slot.
            if owned is not None:
                try:
                    await asyncio.shield(self._stop(identity, owned, self._timeout))
                except BaseException:
                    pass
            self._scheduler.mark_unknown(reservation, error_code="GRAPH_OPERATION_UNVERIFIED")
            raise
        # A failed business confirmation leaves a settled graph segment that can
        # be inspected and confirmed again without repeating advance or resume.
        state.confirmations[segment_id] = (evidence, AppliedInputs(batch, position) if batch is not None else None)
        self._confirm_waits(identity, segment_id, evidence)
        if batch is not None:
            assert self._inputs is not None
            self._inputs.confirm_application(identity, AppliedInputs(batch, position), segment_id)
        del state.confirmations[segment_id]
        return position
