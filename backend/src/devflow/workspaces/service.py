"""Workspace registration from trusted filesystem identity observations."""

from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import PureWindowsPath
import sqlite3
from typing import Any
from uuid import uuid4

from contracts.validation import validate
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.health import HealthCapability
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.workspaces.models import FileIdentity, WorkspaceError


@dataclass(frozen=True, slots=True)
class WorkspaceRoot:
    canonical_root: str
    identity: FileIdentity

    def __post_init__(self) -> None:
        path = PureWindowsPath(self.canonical_root)
        if (
            not path.is_absolute() or path.anchor.startswith("\\\\") or path == PureWindowsPath(path.anchor)
            or ".." in path.parts or not 1 <= len(self.canonical_root) <= 4096
            or not isinstance(self.identity, FileIdentity)
            or type(self.identity.volume) is not int or self.identity.volume < 0
            or type(self.identity.file_id) is not int or self.identity.file_id < 0
        ):
            raise WorkspaceError("WORKSPACE_IDENTITY_UNAVAILABLE", "A verified local workspace root is required.")

    @property
    def identity_key(self) -> str:
        return f"{self.identity.volume}:{self.identity.file_id}"


def _overlap(first: str, second: str) -> bool:
    left, right = PureWindowsPath(first), PureWindowsPath(second)
    return left == right or left in right.parents or right in left.parents


class WorkspaceService:
    """The injected observer must reject links/aliases and verify root identity.

    Filesystem observations occur before the short registration transaction.
    Execution must reverify the stored identity before using a workspace.
    """

    def __init__(self, database: SqliteDatabase, *, observe_root: Callable[[str], WorkspaceRoot],
                 health: HealthCapability | None = None) -> None:
        self._database = database
        self._observe_root = observe_root
        self._health = health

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
            "id": "workspace_" + uuid4().hex, "name": name,
            "canonical_root": observed.canonical_root,
            "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        validate("api.schema.json", result, "Workspace", version=2)
        with self._database.transaction() as tx:
            self._ready()
            for row in tx.execute("SELECT canonical_root, root_identity FROM workspaces"):
                if row["root_identity"] == observed.identity_key or _overlap(row["canonical_root"], observed.canonical_root):
                    raise WorkspaceError("WORKSPACE_CONFLICT", "Workspace root is already registered or overlaps another root.")
            tx.execute(
                "INSERT INTO workspaces (id, name, canonical_root, root_identity, created_at) VALUES (?, ?, ?, ?, ?)",
                (result["id"], name, observed.canonical_root, observed.identity_key, result["created_at"]),
            )
            self._ready()
            tx.commit()
        return result

    def get(self, workspace_id: str) -> dict[str, Any]:
        validate("common.schema.json", workspace_id, "Id", version=2)
        try:
            with self._database.snapshot() as connection:
                row = connection.execute(
                    "SELECT id, name, canonical_root, created_at FROM workspaces WHERE id=?", (workspace_id,),
                ).fetchone()
        except (sqlite3.DatabaseError, StorageError):
            if self._health is not None:
                self._health.storage_fault("WORKSPACE_STORAGE_FAILED")
            raise
        if row is None:
            raise WorkspaceError("WORKSPACE_NOT_FOUND", "Workspace does not exist.")
        return dict(row)
