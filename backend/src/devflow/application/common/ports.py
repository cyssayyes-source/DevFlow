"""Small application-facing capability ports."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class ArtifactRegistry(Protocol):
    def get_artifact(self, artifact_id: str) -> Any | None: ...


class InternalArtifactReader(Protocol):
    def read_internal(self, reference: Any, *, run_id: str) -> bytes: ...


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
        self, scope: str, idempotency_key: str, request: Any,
    ) -> CommandReceipt | None: ...

    def store_receipt(
        self, scope: str, idempotency_key: str, request: Any,
        response_status: int, response_body: Any, created_at: str,
    ) -> CommandReceipt: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...
