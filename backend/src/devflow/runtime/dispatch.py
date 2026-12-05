"""A single bounded graph operation, durably reserved and explicitly drained."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from contracts.validation import loads
from devflow.agent.graph_documents import encode_graph_document
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.graph import GraphIdentity, GraphPort, GraphPosition
from devflow.runtime.scheduler import Operation, RunScheduler


class GraphCoordinator:
    """Only the composition root supplies graph factories and initial state.

    This capability is not exposed to HTTP or graph nodes. Human/input dispatch
    is added only with its durable A5 ledger; ordinary advance never consumes it.
    """

    def __init__(self, scheduler: RunScheduler, factory: Callable[[GraphIdentity], GraphPort], *,
                 drain_timeout: float = 10.0) -> None:
        if not 0 < drain_timeout <= 60:
            raise ValueError("Drain timeout must be in (0, 60]")
        self._scheduler, self._factory, self._timeout = scheduler, factory, drain_timeout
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

    async def _execute(self, identity: GraphIdentity, segment_id: str, *, initial: dict[str, Any] | None = None,
                       expected: GraphPosition | None = None) -> GraphPosition:
        operation: Operation = "start" if initial is not None else "advance"
        request = {"initial": initial} if initial is not None else {"expected": loads(encode_graph_document(expected))}
        known = self._scheduler.completed(identity, segment_id=segment_id, operation=operation, request=request)
        if known is not None:
            return known
        reservation = self._scheduler.reserve(identity, segment_id=segment_id, operation=operation, request=request)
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
                position = await driver.advance(expected)
            drain = await driver.stop_and_drain(timeout=self._timeout)
            self._scheduler.settle(reservation, position, drain)
            return position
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
