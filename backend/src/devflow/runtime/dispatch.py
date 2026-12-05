"""A single bounded graph operation, durably reserved and explicitly drained."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import asdict
from typing import Any, Protocol

from contracts.validation import loads
from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.graph import (
    AppliedInputs, GraphIdentity, GraphPort, GraphPosition, InputBatch,
    ResumeIntent, WaitBinding, WaitEvidence,
)
from devflow.runtime.scheduler import Operation, RunScheduler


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

    async def _reconcile_waits(self, position: GraphPosition, segment_id: str) -> None:
        if self._human is None or not self._human.pending_bindings(position.identity):
            return
        driver = self._factory(position.identity)
        try:
            if await driver.inspect() != position:
                raise AdmissionDenied("GRAPH_POSITION_CONFLICT")
            evidence = await self._wait_evidence(driver, position.identity)
        finally:
            cleanup = asyncio.create_task(driver.stop_and_drain(timeout=self._timeout))
            self._retain_cleanup(cleanup)
            drain = await asyncio.shield(cleanup)
        if (drain.identity != position.identity or drain.checkpoint_id != position.checkpoint_id
                or not drain.driver_stopped or not drain.writers_stopped
                or drain.pending_writes != 0 or drain.write_failures != 0):
            raise AdmissionDenied("GRAPH_DRAIN_UNVERIFIED")
        self._confirm_waits(position.identity, segment_id, evidence)

    async def _execute(self, identity: GraphIdentity, segment_id: str, *, initial: dict[str, Any] | None = None,
                       expected: GraphPosition | None = None, intent: ResumeIntent | None = None,
                       batch: InputBatch | None = None) -> GraphPosition:
        operation: Operation = ("start" if initial is not None else "resume" if intent is not None
                                else "apply_inputs" if batch is not None else "advance")
        request = {"initial": initial} if initial is not None else {"expected": loads(encode_graph_document(expected))}
        if intent is not None:
            request["intent"] = loads(encode_graph_document(intent))
        if batch is not None:
            request["batch"] = loads(encode_graph_document(batch))
        known = self._scheduler.completed(identity, segment_id=segment_id, operation=operation, request=request)
        if known is not None:
            await self._reconcile_waits(known, segment_id)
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

        reservation = self._scheduler.reserve(identity, segment_id=segment_id, operation=operation, request=request,
                                              reservation_check=check if expected is not None and (
                                                  self._human is not None or self._inputs is not None) else None)
        driver: GraphPort | None = None
        try:
            driver = self._factory(identity)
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
            evidence = await self._wait_evidence(driver, identity)
            drain = await driver.stop_and_drain(timeout=self._timeout)
            self._scheduler.settle(reservation, position, drain)
        except BaseException:
            # Shield cleanup from the caller's cancellation. A further cancellation
            # still leaves an unknown durable reservation retaining its slot.
            if driver is not None:
                try:
                    cleanup = asyncio.create_task(driver.stop_and_drain(timeout=self._timeout))
                    self._retain_cleanup(cleanup)
                    await asyncio.shield(cleanup)
                except BaseException:
                    pass
            self._scheduler.mark_unknown(reservation, error_code="GRAPH_OPERATION_UNVERIFIED")
            raise
        # A failed business confirmation leaves a settled graph segment that can
        # be inspected and confirmed again without repeating advance or resume.
        self._confirm_waits(identity, segment_id, evidence)
        if batch is not None:
            assert self._inputs is not None
            self._inputs.confirm_application(identity, AppliedInputs(batch, position), segment_id)
        return position
