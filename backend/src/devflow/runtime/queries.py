"""Legacy SQLite constructor for Run observation callers."""

import sqlite3

from devflow.application.common.errors import QueryError as QueryError
from devflow.application.runs.queries import EventPage as EventPage
from devflow.application.runs.observation import RunQueries as _RunQueries
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.observation import SqliteObservationStore
from devflow.infrastructure.sqlite.repositories.accounting import read_budget, read_loop_accounting, read_run_limits


class RunQueries(_RunQueries[sqlite3.Connection]):
    def __init__(self, database: SqliteDatabase) -> None:
        self.database = database
        super().__init__(SqliteObservationStore(database), limits=read_run_limits,
                         budget=read_budget, accounting=read_loop_accounting)
