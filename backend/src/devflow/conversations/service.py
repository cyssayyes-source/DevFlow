"""Persistent Session creation; Run control remains in runtime use cases."""

from contextlib import nullcontext
from datetime import datetime, timezone
import sqlite3
from typing import Any
from uuid import uuid4

from contracts.validation import validate
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.health import HealthCapability
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.workspaces.models import WorkspaceError


class ConversationService:
    def __init__(self, database: SqliteDatabase, *, health: HealthCapability | None = None) -> None:
        self._database = database
        self._health = health

    def _ready(self) -> None:
        if self._health is not None:
            state = self._health.snapshot()
            if state.status != "healthy":
                raise AdmissionDenied("BACKEND_NOT_READY")
            if state.maintenance_reasons:
                raise AdmissionDenied("ADMISSION_CLOSED")

    def create_session(self, *, workspace_id: str, title: str) -> dict[str, Any]:
        with self._health.lifecycle.operation() if self._health is not None else nullcontext():
            try:
                self._ready()
                return self._create_session(workspace_id=workspace_id, title=title)
            except (sqlite3.DatabaseError, StorageError):
                if self._health is not None:
                    self._health.storage_fault("SESSION_STORAGE_FAILED")
                raise

    def _create_session(self, *, workspace_id: str, title: str) -> dict[str, Any]:
        validate("api.schema.json", {"workspace_id": workspace_id, "title": title}, "CreateSessionRequest", version=2)
        result = {
            "id": "session_" + uuid4().hex, "workspace_id": workspace_id, "title": title,
            "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "archived_at": None, "current_run": None,
        }
        validate("api.schema.json", result, "Session", version=2)
        with self._database.transaction() as tx:
            self._ready()
            if tx.execute("SELECT 1 FROM workspaces WHERE id=?", (workspace_id,)).fetchone() is None:
                raise WorkspaceError("WORKSPACE_NOT_FOUND", "Workspace does not exist.")
            tx.execute(
                "INSERT INTO sessions (id, workspace_id, title, archived_at, created_at) VALUES (?, ?, ?, NULL, ?)",
                (result["id"], workspace_id, title, result["created_at"]),
            )
            self._ready()
            tx.commit()
        return result
