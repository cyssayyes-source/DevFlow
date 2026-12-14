"""Local lifecycle ingress and retained work, independent of storage freezes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Iterator
from contextlib import contextmanager
from threading import RLock, get_ident
from typing import Any, Protocol, TypeVar
from weakref import WeakSet

from devflow.application.common.errors import AdmissionDenied


T = TypeVar("T")


class ExecutionCaptureOwner(Protocol):
    def capture_idle(self) -> None: ...


class LifecycleHold:
    """Closed ingress; watcher suspension and storage freezes are separate."""

    def __init__(self, gate: LifecycleGate, token: object,
                 watchers: tuple[tuple[object, asyncio.Task[None]], ...]) -> None:
        self._gate, self._token = gate, token
        self.watchers = tuple(owner for owner, _ in watchers)
        self._registered = watchers
        self.execution_owners = tuple(gate._execution_owners)
        self._thread = get_ident()

    def require_held(self) -> None:
        with self._gate._lock:
            if (get_ident() != self._thread or self._gate._hold is not self._token
                    or self._gate._operations or tuple(self._gate._watchers.items()) != self._registered
                    or set(self._gate._execution_owners) != set(self.execution_owners)):
                raise AdmissionDenied("LIFECYCLE_HOLD_UNVERIFIED")


class LifecycleGate:
    """Track actual operations, including queued callbacks and shielded tasks.

    A hold refuses busy entry rather than cancelling execution. Original watcher
    tasks retain access to account time while acquiring/releasing their own
    update holds. They must be suspended before a caller freezes any store.
    Task identity is explicit; child tasks inherit no maintenance privilege.
    """

    def __init__(self) -> None:
        self._lock = RLock()
        self._hold: object | None = None
        self._operations: set[object] = set()
        self._watchers: dict[object, asyncio.Task[None]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._execution_owners: WeakSet[ExecutionCaptureOwner] = WeakSet()

    def register_execution_owner(self, owner: ExecutionCaptureOwner) -> None:
        with self._lock:
            if self._hold is not None:
                raise AdmissionDenied("LIFECYCLE_INGRESS_CLOSED")
            self._execution_owners.add(owner)

    @staticmethod
    def _task() -> asyncio.Task[Any] | None:
        try:
            return asyncio.current_task()
        except RuntimeError:
            return None

    def _enter(self) -> object:
        with self._lock:
            if (self._hold is not None and self._task() not in self._watchers.values()
                    and self._task() not in self._tasks):
                raise AdmissionDenied("LIFECYCLE_INGRESS_CLOSED")
            token = object()
            self._operations.add(token)
            return token

    def _leave(self, token: object) -> None:
        with self._lock:
            self._operations.remove(token)

    @contextmanager
    def operation(self) -> Iterator[None]:
        token = self._enter()
        try:
            yield
        finally:
            self._leave(token)

    def spawn(self, factory: Callable[[], Coroutine[Any, Any, T]]) -> asyncio.Task[T]:
        """Reserve before scheduling; release only when the original task ends."""
        token = self._enter()

        async def run() -> T:
            return await factory()

        coroutine = run()
        try:
            task = asyncio.get_running_loop().create_task(coroutine)
        except BaseException:
            coroutine.close()
            self._leave(token)
            raise
        with self._lock:
            self._tasks.add(task)

        def done(completed: asyncio.Task[T]) -> None:
            with self._lock:
                self._tasks.remove(completed)
                self._leave(token)
            if not completed.cancelled():
                completed.exception()

        task.add_done_callback(done)
        return task

    def schedule(self, loop: asyncio.AbstractEventLoop, callback: Callable[[], None]) -> None:
        """A queued lifecycle callback remains visible before it starts."""
        token = self._enter()

        def run() -> None:
            try:
                callback()
            finally:
                self._leave(token)

        try:
            loop.call_soon_threadsafe(run)
        except BaseException:
            self._leave(token)
            raise

    def register_watcher(self, owner: object, task: asyncio.Task[None]) -> None:
        with self._lock:
            if self._hold is not None:
                raise AdmissionDenied("LIFECYCLE_INGRESS_CLOSED")
            if owner in self._watchers or task.done() or task.get_loop() is not asyncio.get_running_loop():
                raise AdmissionDenied("LIFECYCLE_WATCHER_CONFLICT")
            self._watchers[owner] = task

    def unregister_watcher(self, owner: object, task: asyncio.Task[None]) -> None:
        with self._lock:
            if self._watchers.get(owner) is not task:
                raise AdmissionDenied("LIFECYCLE_WATCHER_CONFLICT")
            del self._watchers[owner]

    @contextmanager
    def hold_ingress(self) -> Iterator[LifecycleHold]:
        token = object()
        with self._lock:
            if self._hold is not None or self._operations:
                raise AdmissionDenied("LIFECYCLE_BUSY")
            if self._watchers:
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError as error:
                    raise AdmissionDenied("LIFECYCLE_LOOP_CONFLICT") from error
                if any(task.get_loop() is not loop for task in self._watchers.values()):
                    raise AdmissionDenied("LIFECYCLE_LOOP_CONFLICT")
            self._hold = token
            proof = LifecycleHold(self, token, tuple(self._watchers.items()))
        try:
            yield proof
        finally:
            with self._lock:
                if self._hold is token:
                    self._hold = None
