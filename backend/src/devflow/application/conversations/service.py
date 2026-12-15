"""Persistent Session creation; Run control remains in runtime use cases."""

from contextlib import nullcontext
from datetime import datetime, timezone
import sqlite3
from typing import Any
from uuid import uuid4

from contracts.validation import validate
from devflow.application.common.health import HealthCapability
from devflow.application.common.errors import AdmissionDenied
from devflow.application.conversations.ports import ConversationStore
from devflow.application.common.errors import StorageError
from devflow.workspaces.models import WorkspaceError


class ConversationService:
    def __init__(self, store: ConversationStore, *, health: HealthCapability | None = None) -> None:
        self._store = store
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
                validate("api.schema.json", {"workspace_id": workspace_id, "title": title}, "CreateSessionRequest", version=2)
                result = {
                    "id": "session_" + uuid4().hex, "workspace_id": workspace_id, "title": title,
                    "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                    "archived_at": None, "current_run": None,
                }
                validate("api.schema.json", result, "Session", version=2)
                with self._store.transaction() as (tx, sessions):
                    self._ready()
                    if not sessions.workspace_exists(workspace_id):
                        raise WorkspaceError("WORKSPACE_NOT_FOUND", "Workspace does not exist.")
                    sessions.create(result)
                    self._ready()
                    tx.commit()
                return result
            except (sqlite3.DatabaseError, StorageError):
                if self._health is not None:
                    self._health.storage_fault("SESSION_STORAGE_FAILED")
                raise
