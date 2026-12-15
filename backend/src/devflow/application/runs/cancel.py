"""Cancellation command validation and versioned receipt policy."""

from collections.abc import Callable
from typing import Any, Protocol

from contracts.validation import validate
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.ports import RunRow


TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


def validate_cancel(expected_run_version: int, idempotency_key: str) -> None:
    validate("api.schema.json", {"expected_run_version": expected_run_version}, "VersionRequest", version=2)
    if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128:
        raise ValueError("A bounded idempotency key is required")


def cancellation_receipt(
    identity: dict[str, Any],
    command_id: str,
    status: str,
    version: int,
    expected_version: int,
) -> tuple[int, dict[str, Any]]:
    if version != expected_version:
        raise AdmissionDenied("RUN_VERSION_CONFLICT")
    terminal = status in TERMINAL
    return (200 if terminal else 202), {
        "identity": identity,
        "command_id": command_id,
        "run_id": identity["run_id"],
        "status": status if terminal else "cancelling",
        "run_version": version if terminal else version + 1,
    }


class CancellationLedger(Protocol):
    """Stage cancellation evidence on the caller's existing transaction."""

    def prior(self, key: str, request: dict[str, Any]) -> dict[str, Any] | None: ...

    def mark_cancelling(self, previous: str, now: str) -> None: ...

    def store(self, key: str, request: dict[str, Any], code: int, response: dict[str, Any], now: str) -> None: ...


def stage_cancel(
    ledger: CancellationLedger,
    identity: dict[str, Any],
    *,
    expected_run_version: int,
    idempotency_key: str,
    owned_run: Callable[[], RunRow],
    timestamp: Callable[[], str],
) -> dict[str, Any]:
    """Verify ownership even on replay, but check the version only for new commands."""
    validate_cancel(expected_run_version, idempotency_key)
    request = {"identity": identity, "expected_run_version": expected_run_version}
    row = owned_run()
    prior = ledger.prior(idempotency_key, request)
    if prior is not None:
        return prior
    code, response = cancellation_receipt(
        identity,
        idempotency_key,
        row["status"],
        row["version"],
        expected_run_version,
    )
    now = timestamp()
    if row["status"] not in TERMINAL:
        ledger.mark_cancelling(row["status"], now)
    ledger.store(idempotency_key, request, code, response, now)
    return response
