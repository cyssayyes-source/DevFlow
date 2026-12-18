"""Workspace registration use cases over verified filesystem observations."""

from collections.abc import Callable
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import PureWindowsPath
import sqlite3
from typing import Any
from uuid import uuid4

from contracts.validation import validate
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.common.health import HealthCapability
from devflow.application.workspaces.ports import WorkspaceRegistrationStore
from devflow.workspaces.models import WorkspaceError, WorkspaceRoot


def _overlap(first: str, second: str) -> bool:
    left, right = PureWindowsPath(first), PureWindowsPath(second)
    return left == right or left in right.parents or right in left.parents


class WorkspaceRegistrationService:
    """Apply registration policy while the store owns atomic persistence."""

    def __init__(
        self, store: WorkspaceRegistrationStore, *, observe_root: Callable[[str], WorkspaceRoot],
        health: HealthCapability | None = None,
    ) -> None:
        self._store, self._observe_root, self._health = store, observe_root, health

    def _ready(self) -> None:
        if self._health is not None:
            state = self._health.snapshot()
            if state.status != "healthy":
                raise AdmissionDenied("BACKEND_NOT_READY")
            if state.maintenance_reasons:
                raise AdmissionDenied("ADMISSION_CLOSED")

    def create(self, *, name: str, root: str) -> dict[str, Any]:
        with self._health.lifecycle.operation() if self._health is not None else nullcontext():
            try:
                self._ready()
                return self._create(name=name, root=root)
            except (sqlite3.DatabaseError, StorageError):
                if self._health is not None:
                    self._health.storage_fault("WORKSPACE_STORAGE_FAILED")
                raise

    def _create(self, *, name: str, root: str) -> dict[str, Any]:
        validate("api.schema.json", {"name": name, "root": root}, "CreateWorkspaceRequest", version=2)
        observed = self._observe_root(root)
        if not isinstance(observed, WorkspaceRoot):
            raise WorkspaceError("WORKSPACE_IDENTITY_UNAVAILABLE", "Workspace identity was not verified.")
        result = {
            "id": "workspace_" + uuid4().hex,
            "name": name,
            "canonical_root": observed.canonical_root,
            "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        validate("api.schema.json", result, "Workspace", version=2)
        with self._store.transaction() as tx:
            self._ready()
            for existing in tx.registered_roots():
                if (existing["root_identity"] == observed.identity_key
                        or _overlap(existing["canonical_root"], observed.canonical_root)):
                    raise WorkspaceError(
                        "WORKSPACE_CONFLICT", "Workspace root is already registered or overlaps another root.",
                    )
            tx.insert(result | {"root_identity": observed.identity_key})
            self._ready()
            tx.commit()
        return result

    def get(self, workspace_id: str) -> dict[str, Any]:
        validate("common.schema.json", workspace_id, "Id", version=2)
        try:
            row = self._store.get(workspace_id)
        except (sqlite3.DatabaseError, StorageError):
            if self._health is not None:
                self._health.storage_fault("WORKSPACE_STORAGE_FAILED")
            raise
        if row is None:
            raise WorkspaceError("WORKSPACE_NOT_FOUND", "Workspace does not exist.")
        return {key: row[key] for key in ("id", "name", "canonical_root", "created_at")}
