"""Trusted, projection-only hooks and a bounded optional trace queue."""

from __future__ import annotations

from queue import Empty, Full, Queue
from threading import Lock
from typing import cast

from contracts.validation import ContractError, loads
from devflow.runtime.ports.tools import ArtifactRef, HookDecision, HookView, ToolTrace

from .validation import ArtifactReader, canonical_bytes, read_artifact, validate_harness


class ProjectionIntegrityHook:
    """No executor or credential access; runtime owns ordering and persistence."""

    def __init__(self, reader: ArtifactReader, *, maximum_bytes: int = 65536) -> None:
        if not 1 <= maximum_bytes <= 1048576:
            raise ValueError("Invalid projection size limit")
        self._reader = reader
        self._maximum = maximum_bytes

    def _check_projection(self, ref: ArtifactRef) -> None:
        validate_harness("ProjectionRef", ref)
        read_artifact(self._reader, ref, self._maximum)

    async def before_call(self, view: HookView) -> HookDecision:
        validate_harness("HookView", view)
        self._check_projection(view["arguments_projection_ref"])
        return {"kind": "continue"}

    async def after_call(self, view: HookView, result_projection_ref: ArtifactRef) -> None:
        validate_harness("HookView", view)
        self._check_projection(result_projection_ref)


class BoundedTraceQueue:
    """Nonblocking optional transport; never used for required audit evidence."""

    def __init__(self, *, capacity: int = 256, max_event_bytes: int = 16384) -> None:
        if not 1 <= capacity <= 4096 or not 1 <= max_event_bytes <= 65536:
            raise ValueError("Invalid trace queue limits")
        self._queue: Queue[ToolTrace] = Queue(capacity)
        self._maximum = max_event_bytes
        self._counter_lock = Lock()
        self._dropped = 0

    @property
    def dropped(self) -> int:
        with self._counter_lock:
            return self._dropped

    def offer(self, event: ToolTrace) -> bool:
        try:
            # Validate the exact owned snapshot that will enter the queue.
            snapshot = cast(ToolTrace, loads(canonical_bytes(event, self._maximum)))
            validate_harness("ToolTrace", snapshot)
            self._queue.put_nowait(snapshot)
            return True
        except (ContractError, Full):
            with self._counter_lock:
                self._dropped += 1
            return False

    def take(self) -> ToolTrace | None:
        try:
            return self._queue.get_nowait()
        except Empty:
            return None
