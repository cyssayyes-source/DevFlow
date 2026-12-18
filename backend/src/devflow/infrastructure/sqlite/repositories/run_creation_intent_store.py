"""Transactional SQLite adapter for Run creation intent application commands."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import sqlite3
from typing import Any, cast

from devflow.application.runs.creation_intent_service import IntentStore, IntentUnitOfWork
from devflow.application.runs.ports import RunRow
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import run_intents


class SqliteRunCreationIntentStore(IntentStore):
    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    @staticmethod
    def adapt(reader: SqliteUnitOfWork | sqlite3.Connection) -> IntentUnitOfWork:
        return _SqliteIntentUnitOfWork(reader)

    @contextmanager
    def transaction(self) -> Iterator[IntentUnitOfWork]:
        with self._database.transaction() as transaction:
            yield _SqliteIntentUnitOfWork(transaction)

    @contextmanager
    def snapshot(self) -> Iterator[IntentUnitOfWork]:
        with self._database.snapshot() as connection:
            yield _SqliteIntentUnitOfWork(connection)


class _SqliteIntentUnitOfWork(IntentUnitOfWork):
    def __init__(self, transaction: SqliteUnitOfWork | sqlite3.Connection) -> None:
        self._transaction = transaction

    @property
    def native_transaction(self) -> object:
        return self._transaction

    def load(self, intent_id: str) -> sqlite3.Row | None:
        return run_intents.load(self._transaction, intent_id)

    def existing(self, session_id: str, key: str) -> sqlite3.Row | None:
        if not isinstance(self._transaction, SqliteUnitOfWork):
            raise RuntimeError("Existing-intent lookup requires a write transaction")
        return run_intents.existing(self._transaction, session_id, key)

    def has_receipt(self, scope: str, key: str) -> bool:
        return run_intents.has_receipt(self._transaction, scope, key)

    def insert(self, document: dict[str, Any], encoded: str, digest: str) -> None:
        if not isinstance(self._transaction, SqliteUnitOfWork):
            raise RuntimeError("Intent insertion requires a write transaction")
        run_intents.insert(self._transaction, document, encoded, digest)

    def receipt_facts(
        self, intent: RunRow,
    ) -> tuple[sqlite3.Row | None, sqlite3.Row | None, sqlite3.Row | None]:
        if not isinstance(self._transaction, (SqliteUnitOfWork, sqlite3.Connection)):
            raise RuntimeError("Unsupported SQLite reader")
        return run_intents.receipt_facts(self._transaction, cast(sqlite3.Row, intent))

    def confirmation_used(self, instance_id: str, scope: str, confirmation_id: str) -> bool:
        if not isinstance(self._transaction, SqliteUnitOfWork):
            raise RuntimeError("Confirmation check requires a write transaction")
        return run_intents.confirmation_used(self._transaction, instance_id, scope, confirmation_id)

    def consume(
        self, intent_id: str, run_id: str, confirmation_id: str, receipt_hash: str, consumed_at: str,
    ) -> None:
        if not isinstance(self._transaction, SqliteUnitOfWork):
            raise RuntimeError("Intent consumption requires a write transaction")
        run_intents.consume(self._transaction, intent_id, run_id, confirmation_id, receipt_hash, consumed_at)

    def revoke(self, intent_id: str, revoked_at: str) -> None:
        if not isinstance(self._transaction, SqliteUnitOfWork):
            raise RuntimeError("Intent revocation requires a write transaction")
        run_intents.revoke(self._transaction, intent_id, revoked_at)

    def commit(self) -> None:
        if not isinstance(self._transaction, SqliteUnitOfWork):
            raise RuntimeError("Read snapshots cannot commit")
        self._transaction.commit()
