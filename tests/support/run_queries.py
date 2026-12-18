"""SQLite-backed Run query factory for tests and producer fixtures."""

import sqlite3

from devflow.application.runs.observation import RunQueries as ApplicationRunQueries
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.accounting import read_budget, read_loop_accounting, read_run_limits
from devflow.infrastructure.sqlite.repositories.observation import SqliteObservationStore


def run_queries(database: SqliteDatabase) -> ApplicationRunQueries[sqlite3.Connection]:
    """Build the production application query service with its SQLite adapters."""
    return ApplicationRunQueries(
        SqliteObservationStore(database),
        limits=read_run_limits,
        budget=read_budget,
        accounting=read_loop_accounting,
    )


def reopened_run_queries(path: str) -> ApplicationRunQueries[sqlite3.Connection]:
    """Reopen a database file for tests of persisted cursor and snapshot behavior."""
    return run_queries(SqliteDatabase(path))
