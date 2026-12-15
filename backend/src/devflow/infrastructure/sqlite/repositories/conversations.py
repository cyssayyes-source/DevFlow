"""SQLite implementation of Session persistence capabilities."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from devflow.application.common.ports import BusinessUnitOfWork
from devflow.application.conversations.ports import SessionWriter
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.database import SqliteUnitOfWork


class SqliteSessionWriter:
    def __init__(self, tx: SqliteUnitOfWork) -> None:
        self._tx = tx

    def workspace_exists(self, workspace_id: str) -> bool:
        return self._tx.execute("SELECT 1 FROM workspaces WHERE id=?", (workspace_id,)).fetchone() is not None

    def create(self, session: dict[str, Any]) -> None:
        self._tx.execute(
            "INSERT INTO sessions (id, workspace_id, title, archived_at, created_at) VALUES (?, ?, ?, NULL, ?)",
            (session["id"], session["workspace_id"], session["title"], session["created_at"]),
        )


class SqliteConversationStore:
    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    @contextmanager
    def transaction(self) -> Iterator[tuple[BusinessUnitOfWork, SessionWriter]]:
        with self._database.transaction() as tx:
            yield tx, SqliteSessionWriter(tx)
