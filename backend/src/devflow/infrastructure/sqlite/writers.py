"""Actual local SQLite transaction owners, separate from pending freeze writers."""

from threading import Lock, get_ident
from weakref import WeakKeyDictionary

from devflow.infrastructure.write_barrier import WriteBarrier


class LocalSqliteWriters:
    def __init__(self) -> None:
        self._lock = Lock()
        self._owners: dict[str, int] = {}

    def acquired(self, transaction_id: str) -> None:
        with self._lock:
            self._owners[transaction_id] = get_ident()

    def released(self, transaction_id: str) -> None:
        with self._lock:
            self._owners.pop(transaction_id, None)

    def active_elsewhere(self) -> bool:
        thread = get_ident()
        with self._lock:
            return any(owner != thread for owner in self._owners.values())


_registry_lock = Lock()
_registry: WeakKeyDictionary[WriteBarrier, LocalSqliteWriters] = WeakKeyDictionary()


def local_sqlite_writers(barrier: WriteBarrier) -> LocalSqliteWriters:
    with _registry_lock:
        writers = _registry.get(barrier)
        if writers is None:
            writers = LocalSqliteWriters()
            _registry[barrier] = writers
        return writers
