"""In-process writer exclusion for a trusted local storage adapter boundary."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import math
import os
from pathlib import Path
import threading
import time
from weakref import WeakValueDictionary


class WriteBarrierError(RuntimeError):
    """Expected maintenance exclusion, distinct from a failed durable write."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class WriteFreeze:
    """A live local capability, not serializable evidence of execution retirement."""

    def __init__(self, barrier: WriteBarrier, token: object) -> None:
        self._barrier, self._token = barrier, token

    def require_held(self) -> None:
        with self._barrier._condition:
            if self._barrier._freeze is not self._token or self._barrier._writers:
                raise WriteBarrierError("STORAGE_FREEZE_NOT_HELD")


class WriteBarrier:
    """Reject new writers, then wait for original synchronous writers to leave.

    This does not stop execution or protect against another process. A lifecycle
    coordinator must first close admission and drain actual owners, retain the
    data-directory lease, and freeze checkpoint writes separately.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._condition = threading.Condition()
        self._writers: dict[int, int] = {}
        self._freeze: object | None = None

    @contextmanager
    def writer(self) -> Iterator[None]:
        thread = threading.get_ident()
        with self._condition:
            if self._freeze is not None:
                raise WriteBarrierError("STORAGE_WRITES_FROZEN")
            self._writers[thread] = self._writers.get(thread, 0) + 1
        try:
            yield
        finally:
            with self._condition:
                count = self._writers[thread] - 1
                if count:
                    self._writers[thread] = count
                else:
                    del self._writers[thread]
                self._condition.notify_all()

    @contextmanager
    def hold(self, *, timeout: float = 5.0) -> Iterator[WriteFreeze]:
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Storage freeze timeout must be in (0, 60]")
        token = object()
        expires = time.monotonic() + timeout
        with self._condition:
            if self._freeze is not None or threading.get_ident() in self._writers:
                raise WriteBarrierError("STORAGE_FREEZE_CONFLICT")
            self._freeze = token
            self._condition.notify_all()
        try:
            with self._condition:
                while self._writers:
                    remaining = expires - time.monotonic()
                    if remaining <= 0:
                        raise WriteBarrierError("STORAGE_FREEZE_TIMEOUT")
                    self._condition.wait(remaining)
            yield WriteFreeze(self, token)
        finally:
            with self._condition:
                if self._freeze is token:
                    self._freeze = None
                    self._condition.notify_all()


_registry_lock = threading.Lock()
_barriers: WeakValueDictionary[str, WriteBarrier] = WeakValueDictionary()


def storage_write_barrier(path: Path) -> WriteBarrier:
    """Share a fence across adapter instances using the same canonical location."""
    resolved = Path(path).resolve()
    key = os.path.normcase(str(resolved))
    with _registry_lock:
        barrier = _barriers.get(key)
        if barrier is None:
            barrier = WriteBarrier(resolved)
            _barriers[key] = barrier
        return barrier
