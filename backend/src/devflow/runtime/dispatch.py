"""A single bounded graph operation, durably reserved and explicitly drained."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import sqlite3
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from contracts.validation import loads
from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.graph import (
    AppliedInputs, DrainEvidence, GraphIdentity, GraphPort, GraphPosition, InputBatch,
    ResumeIntent, WaitBinding, WaitEvidence,
)
from devflow.runtime.scheduler import Operation, RunScheduler, SegmentReservation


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


@dataclass
class _OwnedSegment:
    reservation: SegmentReservation
    position_sha256: str | None = None
    drain_sha256: str | None = None


@dataclass
class _RunOwnership:
    closed: bool = False
    drained: bool = False
    operations: dict[asyncio.Future[None], asyncio.Task[Any]] = field(default_factory=dict)
    drivers: dict[int, _OwnedDriver] = field(default_factory=dict)
    cleanup: set[asyncio.Task[DrainEvidence]] = field(default_factory=set)
    segments: dict[str, _OwnedSegment] = field(default_factory=dict)
    stopped_drivers: int = 0
    confirmations: dict[str, tuple[tuple[WaitEvidence, ...], AppliedInputs | None]] = field(default_factory=dict)


class GraphCoordinator:
    """Only the composition root supplies graph factories and initial state.

    This capability is not exposed to HTTP or graph nodes. Human dispatch requires
    the business wait ledger; ordinary advance never consumes a resume intent.
    """

    def __init__(self, scheduler: RunScheduler, factory: Callable[[GraphIdentity], GraphPort], *,
                 drain_timeout: float = 10.0, human: HumanWaitLedger | None = None,
                 inputs: InputApplicationLedger | None = None) -> None:
        if not 0 < drain_timeout <= 60:
            raise ValueError("Drain timeout must be in (0, 60]")
        self._scheduler, self._factory, self._timeout = scheduler, factory, drain_timeout
        self._human = human
        self._inputs = inputs
        self._cleanup: set[asyncio.Task[Any]] = set()
        self._runs: dict[GraphIdentity, _RunOwnership] = {}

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

    def _driver(self, identity: GraphIdentity, operation: asyncio.Future[None]) -> _OwnedDriver:
        driver = self._factory(identity)
        owned = _OwnedDriver(driver, operation)
        self._runs[identity].drivers[id(owned)] = owned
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
        if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout < 0:
            raise ValueError("Drain timeout must be finite and nonnegative")
        state = self._runs.get(identity)
        if state is None or not state.closed:
            return False
        state.drained = False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        attempted: set[int] = set()
        while True:
            self._compact(identity, state)
            pending: set[asyncio.Future[Any]] = set(state.operations) | set(state.cleanup)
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
            if not state.operations and not state.cleanup and not state.drivers:
                # Unknown segments remain unsafe even if their local driver stopped.
                if not state.segments or any(item.drain_sha256 is None for item in state.segments.values()):
                    return False
                state.drained = True
                try:
                    with self._scheduler.database.snapshot() as connection:
                        self._retirement_facts(connection, identity)
                except AdmissionDenied:
                    state.drained = False
                    return False
                except BaseException:
                    state.drained = False
                    raise
                return True
            if loop.time() >= deadline or (not state.operations and not state.cleanup
                    and all(key in attempted for key in state.drivers)):
                return False

    def retirement_check(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        """Recheck local retirement and exact persisted evidence in the caller's UoW."""
        return self._retirement_facts(tx, identity)

    def _retirement_facts(self, tx: SqliteUnitOfWork | sqlite3.Connection,
                           identity: GraphIdentity) -> dict[str, Any]:
        state = self._runs.get(identity)
        if (state is None or not state.closed or not state.drained or state.operations
                or state.cleanup or state.drivers or not state.segments):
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
            if owned is None or row["status"] != "settled":
                raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
            reservation = owned.reservation
            if (reservation.identity != identity or row["execution_epoch"] != identity.execution_epoch
                    or row["worker_id"] != reservation.worker_id or reservation.worker_id != self._scheduler.worker_id
                    or row["operation"] != reservation.operation or row["request_hash"] != reservation.request_hash
                    or row["position"] is None or row["drain"] is None
                    or hashlib.sha256(row["position"].encode("utf-8")).hexdigest() != owned.position_sha256
                    or hashlib.sha256(row["drain"].encode("utf-8")).hexdigest() != owned.drain_sha256):
                raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
            facts.append({"segment_id": row["id"], "operation": reservation.operation,
                          "request_hash": reservation.request_hash, "position_sha256": owned.position_sha256,
                          "drain_sha256": owned.drain_sha256})
        return {"identity": asdict(identity), "worker_id": self._scheduler.worker_id,
                "stopped_drivers": state.stopped_drivers, "segments": facts}

    def confirm_retired(self, identity: GraphIdentity) -> None:
        """Finish captured business confirmations without another graph operation."""
        with self._scheduler.database.transaction() as tx:
            self.retirement_check(tx, identity)
        state = self._runs[identity]
        for segment_id, (waits, applied) in tuple(state.confirmations.items()):
            self._confirm_waits(identity, segment_id, waits)
            if applied is not None:
                if self._inputs is None:
                    raise AdmissionDenied("INPUT_CONFIRMATION_REQUIRED")
                self._inputs.confirm_application(identity, applied, segment_id)
            del state.confirmations[segment_id]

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
        state = self._runs.setdefault(identity, _RunOwnership())
        if state.closed:
            raise AdmissionDenied("GRAPH_DISPATCH_STOPPED")
        state.drained = False
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("Graph coordination requires an asyncio task")
        operation = asyncio.get_running_loop().create_future()
        state.operations[operation] = task
        try:
            return await self._execute_operation(identity, segment_id, operation, initial=initial,
                                                 expected=expected, intent=intent, batch=batch)
        finally:
            operation.set_result(None)
            state.operations.pop(operation)
            self._compact(identity, state)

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

        if state.closed:
            raise AdmissionDenied("GRAPH_DISPATCH_STOPPED")
        reservation = self._scheduler.reserve(identity, segment_id=segment_id, operation=operation, request=request,
                                              reservation_check=check if expected is not None and (
                                                  self._human is not None or self._inputs is not None) else None)
        segment = _OwnedSegment(reservation)
        state.segments[segment_id] = segment
        owned: _OwnedDriver | None = None
        try:
            if state.closed:
                raise AdmissionDenied("GRAPH_DISPATCH_STOPPED")
            owned = self._driver(identity, coordination)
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
        except BaseException:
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
