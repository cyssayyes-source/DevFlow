"""Stage Run events on the transaction that owns the corresponding business change."""

from typing import Any

from contracts.accounting_events_v1 import EVENT_SCHEMA_VERSION, EVENT_TYPE
from devflow.application.common.errors import StorageError
from devflow.application.runs.events import event_request
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.accounting import read_budget, read_loop_accounting, read_run_limits


def _cursor(tx: SqliteUnitOfWork, run_id: str, missing: str) -> tuple[int, int]:
    row = tx.execute("SELECT version, last_event_seq FROM runs WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise StorageError(missing)
    return row["version"], row["last_event_seq"]


def append_run_event(tx: SqliteUnitOfWork, run_id: str, kind: str, payload: dict[str, Any], now: str) -> None:
    version, last_seq = _cursor(tx, run_id, "Unknown Run")
    tx.append_events(
        event_request(
            tx.transaction_id,
            run_id,
            version=version,
            last_seq=last_seq,
            kind=kind,
            payload=payload,
            occurred_at=now,
        )
    )


def append_accounting_update(tx: SqliteUnitOfWork, run_id: str, now: str) -> None:
    if read_run_limits(tx, run_id).mode == "budget.v1":
        append_run_event(tx, run_id, "budget.updated", read_budget(tx, run_id), now)
        return
    payload = read_loop_accounting(tx, run_id)
    version, last_seq = _cursor(tx, run_id, "RUN_ACCOUNTING_RUN_UNAVAILABLE")
    tx.append_accounting_events(
        event_request(
            tx.transaction_id,
            run_id,
            version=version,
            last_seq=last_seq,
            schema_version=EVENT_SCHEMA_VERSION,
            kind=EVENT_TYPE,
            payload=payload,
            occurred_at=now,
        )
    )
