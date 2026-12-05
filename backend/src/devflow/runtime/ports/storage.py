"""Framework-independent transaction boundary for business storage."""

from dataclasses import dataclass
from typing import Any, Protocol


class StorageError(RuntimeError):
    """Storage cannot provide the requested durable fact."""


class MigrationError(StorageError):
    """The database and migration history are incompatible."""


class IdempotencyConflict(StorageError):
    """A command key is already bound to a different request."""


@dataclass(frozen=True)
class CommandReceipt:
    scope: str
    idempotency_key: str
    request_hash: str
    response_status: int
    response_body: Any
    created_at: str


class BusinessUnitOfWork(Protocol):
    transaction_id: str

    def append_events(self, request: dict[str, Any]) -> dict[str, Any]: ...

    def find_receipt(
        self, scope: str, idempotency_key: str, request: Any
    ) -> CommandReceipt | None: ...

    def store_receipt(
        self, scope: str, idempotency_key: str, request: Any,
        response_status: int, response_body: Any, created_at: str,
    ) -> CommandReceipt: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...
