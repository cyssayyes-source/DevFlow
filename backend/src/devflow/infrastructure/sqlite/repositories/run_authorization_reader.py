"""SQLite adapter for application Run authorization facts."""

from __future__ import annotations

import sqlite3
from typing import cast

from devflow.application.runs.authorization import RunAuthorizationReader
from devflow.application.runs.ports import RunRow
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import run_intents, run_revocations


class SqliteRunAuthorizationReader(RunAuthorizationReader):
    def __init__(self, transaction: SqliteUnitOfWork) -> None:
        self._transaction = transaction

    def authorization(self, run_id: str) -> RunRow | None:
        return run_intents.authorization(self._transaction, run_id)

    def intent_for_run(self, run_id: str) -> RunRow | None:
        return run_intents.for_run(self._transaction, run_id)

    def receipt_facts(self, intent: RunRow) -> tuple[RunRow | None, RunRow | None, RunRow | None]:
        return run_intents.receipt_facts(self._transaction, cast(sqlite3.Row, intent))

    def is_revoked(self, run_id: str) -> bool:
        return run_revocations.revoked(self._transaction, run_id)
