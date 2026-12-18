"""SQLite adapter for workspace registration transactions and reads."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import cast

from devflow.application.workspaces.ports import (
    WorkspaceRegistrationTransaction,
    WorkspaceRecord,
    WorkspaceRegistrationStore,
)
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork


class SqliteWorkspaceRegistrationTransaction:
    def __init__(self, tx: SqliteUnitOfWork) -> None:
        self._tx = tx

    def registered_roots(self) -> tuple[WorkspaceRecord, ...]:
        rows = self._tx.execute("SELECT canonical_root, root_identity FROM workspaces").fetchall()
        return cast(tuple[WorkspaceRecord, ...], tuple(rows))

    def insert(self, record: dict[str, str]) -> None:
        self._tx.execute(
            "INSERT INTO workspaces (id, name, canonical_root, root_identity, created_at) VALUES (?, ?, ?, ?, ?)",
            (record["id"], record["name"], record["canonical_root"], record["root_identity"], record["created_at"]),
        )

    def commit(self) -> None:
        self._tx.commit()


class SqliteWorkspaceRegistrationStore(WorkspaceRegistrationStore):
    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    @contextmanager
    def transaction(self) -> Iterator[WorkspaceRegistrationTransaction]:
        with self._database.transaction() as tx:
            yield SqliteWorkspaceRegistrationTransaction(tx)

    def get(self, workspace_id: str) -> WorkspaceRecord | None:
        with self._database.snapshot() as reader:
            row = reader.execute(
                "SELECT id, name, canonical_root, created_at FROM workspaces WHERE id=?", (workspace_id,),
            ).fetchone()
        return cast(WorkspaceRecord | None, row)
