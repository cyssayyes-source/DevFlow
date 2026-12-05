"""Persistent Session creation; Run control remains in runtime use cases."""

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from contracts.validation import validate
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.ports.workspace import WorkspaceError


class ConversationService:
    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    def create_session(self, *, workspace_id: str, title: str) -> dict[str, Any]:
        validate("api.schema.json", {"workspace_id": workspace_id, "title": title}, "CreateSessionRequest", version=2)
        result = {
            "id": "session_" + uuid4().hex, "workspace_id": workspace_id, "title": title,
            "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "archived_at": None, "current_run": None,
        }
        validate("api.schema.json", result, "Session", version=2)
        with self._database.transaction() as tx:
            if tx.execute("SELECT 1 FROM workspaces WHERE id=?", (workspace_id,)).fetchone() is None:
                raise WorkspaceError("WORKSPACE_NOT_FOUND", "Workspace does not exist.")
            tx.execute(
                "INSERT INTO sessions (id, workspace_id, title, archived_at, created_at) VALUES (?, ?, ?, NULL, ?)",
                (result["id"], workspace_id, title, result["created_at"]),
            )
            tx.commit()
        return result
