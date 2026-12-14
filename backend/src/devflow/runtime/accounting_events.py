"""Emit the accounting policy actually held by the original Run transaction."""

from contracts.accounting_events_v1 import EVENT_SCHEMA_VERSION, EVENT_TYPE
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.accounting import read_loop_accounting
from devflow.runtime.budgets import read_budget
from devflow.application.common.errors import StorageError
from devflow.runtime.run_limits import read_run_limits
from devflow.runtime.scheduler import _event


def append_accounting_update(tx: SqliteUnitOfWork, run_id: str, now: str) -> None:
    if read_run_limits(tx, run_id).mode == "budget.v1":
        _event(tx, run_id, "budget.updated", read_budget(tx, run_id), now)
        return
    payload = read_loop_accounting(tx, run_id)
    row = tx.execute("SELECT version,last_event_seq FROM runs WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise StorageError("RUN_ACCOUNTING_RUN_UNAVAILABLE")
    tx.append_accounting_events({"transaction_id": tx.transaction_id, "run_id": run_id,
        "expected_run_version": row["version"], "events": [{"schema_version": EVENT_SCHEMA_VERSION,
            "type": EVENT_TYPE, "run_id": run_id, "seq": row["last_event_seq"] + 1,
            "run_version": row["version"], "occurred_at": now, "payload": payload}]})
