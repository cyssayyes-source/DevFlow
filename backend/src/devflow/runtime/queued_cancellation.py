"""Compatibility entry points for caller-owned queued cancellation transactions."""

from functools import partial
import sqlite3
from typing import Any

from devflow.application.runs.queued_cancellation import cancel_queued, never_started
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.messages import MessageRepository
from devflow.infrastructure.sqlite.repositories.run_cancellation import (
    SqliteQueuedCancellationLedger,
    has_execution_history,
)


def never_started_in(tx: SqliteUnitOfWork, row: sqlite3.Row) -> bool:
    return never_started(row, partial(has_execution_history, tx))


def cancel_never_started_in(
    tx: SqliteUnitOfWork, row: sqlite3.Row, *, now: str, messages: MessageRepository
) -> dict[str, Any]:
    return cancel_queued(SqliteQueuedCancellationLedger(tx, messages), row, now)
