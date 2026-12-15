"""Capture original backend identities before binding their claimed Run epochs."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
import json
import os
from pathlib import Path
import stat
from typing import Any

from contracts.validation import loads, validate
from devflow.application.common.time import utc_timestamp
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.application.common.errors import AdmissionDenied
from devflow.application.tool_execution.backend_process import BackendProcessIdentity, BackendProcessProbe
from devflow.application.workspace_protection.checkpoint import CheckpointAbsencePort
from devflow.agent.state.ports import GraphIdentity


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


class BackendOwner:
    """Trusted composition owns capture and store selection, never HTTP callers.

    A legacy worker without a pre-dispatch registration cannot be backfilled for
    recovery. Root exit observations authorize only the zero-history use case.
    """

    def __init__(self, database: SqliteDatabase, lease: DataDirectoryLease,
                 checkpoints: CheckpointAbsencePort, probe: BackendProcessProbe, *,
                 worker_id: str, instance_id: str) -> None:
        validate("common.schema.json", worker_id, "Id", version=2)
        validate("common.schema.json", instance_id, "Id", version=2)
        self.database, self.lease, self.checkpoints, self.probe = database, lease, checkpoints, probe
        self.worker_id, self.instance_id = worker_id, instance_id
        self.identity = probe.capture_current()
        self.storage_binding = self._storage()

    def _storage(self) -> dict[str, Any]:
        self.lease.require_held()
        directory = self.lease.directory.resolve()
        if (self.database.path.resolve() != directory / "business.sqlite3"
                or Path(self.checkpoints.store_path).resolve() != directory / "checkpoints.sqlite3"):
            raise AdmissionDenied("BACKEND_STORE_MISMATCH")
        result: dict[str, Any] = {}
        for name, path in (("directory", directory), ("lease", directory / ".backend.lock"),
                           ("business", self.database.path), ("checkpoint", Path(self.checkpoints.store_path))):
            info = path.lstat()
            expected = stat.S_ISDIR if name == "directory" else stat.S_ISREG
            if (not expected(info.st_mode) or stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
                    or (name != "directory" and info.st_nlink != 1)):
                raise AdmissionDenied("BACKEND_STORE_MISMATCH")
            result[name] = {"path": os.path.normcase(str(path.resolve())),
                            "device": str(info.st_dev), "file_id": str(info.st_ino)}
        return result

    def register(self, *, now: datetime) -> None:
        with self.database.transaction() as tx:
            if self._storage() != self.storage_binding or self.probe.capture_current() != self.identity:
                raise AdmissionDenied("BACKEND_OWNER_CHANGED")
            row = tx.execute("SELECT * FROM backend_owners WHERE worker_id=?", (self.worker_id,)).fetchone()
            if row is not None:
                self.require_current(tx)
                return
            # Registration after acquiring an unbound claim would guess its origin.
            if tx.execute("SELECT 1 FROM runs WHERE worker_id=? LIMIT 1", (self.worker_id,)).fetchone():
                raise AdmissionDenied("BACKEND_OWNER_REGISTRATION_TOO_LATE")
            tx.execute("INSERT INTO backend_owners VALUES(?,?,?,?,?)", (
                self.worker_id, self.instance_id, _json(asdict(self.identity)),
                _json(self.storage_binding), utc_timestamp(now)))
            tx.commit()

    def require_current(self, tx: SqliteUnitOfWork) -> None:
        if self._storage() != self.storage_binding or self.probe.capture_current() != self.identity:
            raise AdmissionDenied("BACKEND_OWNER_CHANGED")
        row = tx.execute("SELECT * FROM backend_owners WHERE worker_id=?", (self.worker_id,)).fetchone()
        if (row is None or row["instance_id"] != self.instance_id
                or loads(row["process_identity"]) != asdict(self.identity)
                or loads(row["storage_binding"]) != self.storage_binding):
            raise AdmissionDenied("BACKEND_OWNER_NOT_REGISTERED")

    def bind_run(self, tx: SqliteUnitOfWork, identity: GraphIdentity, *, now: str) -> None:
        self.require_current(tx)
        tx.execute("INSERT INTO run_backend_owners VALUES(?,?,?,?)", (
            identity.run_id, identity.execution_epoch, self.worker_id, now))

    @staticmethod
    def registered_identity(value: str) -> BackendProcessIdentity:
        return BackendProcessIdentity(**loads(value))
