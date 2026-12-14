"""Internal local export from an exact original-runtime frozen boundary."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import math
from pathlib import Path
import time
from typing import TypeVar
from uuid import uuid4

from devflow.infrastructure.backups import VerifiedBackup, verify_backup
from devflow.infrastructure.backups.business import BackupExportError
from devflow.infrastructure.backups.materialize import materialize_backup
from devflow.infrastructure.backups.staging import private_backup_stage
from devflow.runtime.capture import FrozenRuntime, RuntimeCapture, _join
from devflow.application.common.errors import AdmissionDenied


T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class ExportedBackup:
    path: Path
    backup_id: str
    manifest_sha256: str
    checkpoint_rows: int
    write_rows: int


class BackupPublishedError(BackupExportError):
    """The namespace commit succeeded, but release/confirmation was not verified."""

    def __init__(self, result: ExportedBackup) -> None:
        super().__init__("BACKUP_PUBLISHED_RELEASE_UNVERIFIED")
        self.result = result


async def _worker(action: Callable[[], T]) -> T:
    task = asyncio.create_task(asyncio.to_thread(action))
    await _join(task)
    return task.result()


class BackupExporter:
    """Trusted composition only; parent is not supplied by a renderer or model.

    A passive cancellation leaves the actual export owned. Failed stages remain
    private and unpublished. No workspace, vault or startup secret is traversed.
    """

    def __init__(self, capture: RuntimeCapture, parent: Path) -> None:
        self.capture, self.parent = capture, parent
        self._loop = asyncio.get_running_loop()
        self._task: asyncio.Task[ExportedBackup] | None = None

    async def export(self, *, timeout_seconds: float = 60.0,
                     acquisition_timeout: float = 5.0) -> ExportedBackup:
        if asyncio.get_running_loop() is not self._loop:
            raise AdmissionDenied("BACKUP_LOOP_CONFLICT")
        if type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 120:
            raise ValueError("Export deadline must be in (0, 120]")
        if type(acquisition_timeout) not in (int, float) or not math.isfinite(acquisition_timeout) or not 0 < acquisition_timeout <= 60:
            raise ValueError("Acquisition timeout must be in (0, 60]")
        if self._task is not None and not self._task.done():
            raise AdmissionDenied("BACKUP_BUSY")
        self._task = asyncio.create_task(self._export(float(timeout_seconds), float(acquisition_timeout)))
        self._task.add_done_callback(lambda task: None if task.cancelled() else task.exception())
        return await asyncio.shield(self._task)

    async def wait(self) -> ExportedBackup:
        if asyncio.get_running_loop() is not self._loop or self._task is None:
            raise AdmissionDenied("BACKUP_NOT_STARTED")
        return await asyncio.shield(self._task)

    async def _export(self, timeout: float, acquisition_timeout: float) -> ExportedBackup:
        backup_id = "backup_" + uuid4().hex
        stage_name = "pending_" + backup_id.removeprefix("backup_")
        expires = time.monotonic() + timeout
        created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        verified: VerifiedBackup | None = None
        stage = None

        def remaining() -> float:
            value = expires - time.monotonic()
            if value <= 0:
                raise BackupExportError("BACKUP_EXPORT_TIMEOUT")
            return value

        def receipt(path: Path) -> ExportedBackup:
            assert verified is not None
            return ExportedBackup(path, backup_id, verified.manifest_sha256,
                                  verified.checkpoint_rows, verified.write_rows)

        try:
            with private_backup_stage(self.parent, stage_name=stage_name) as stage:
                async def collect(frozen: FrozenRuntime) -> ExportedBackup:
                    nonlocal verified
                    stage.require_held()
                    await frozen.backup_business_to(stage.path / "business.sqlite3",
                                                    timeout_seconds=min(60.0, remaining()))
                    stage.require_held()
                    await frozen.backup_checkpoints_to(stage.path / "checkpoints.sqlite3",
                                                       timeout_seconds=min(60.0, remaining()))
                    stage.require_held()
                    remaining()
                    await _worker(lambda: materialize_backup(stage.path, self.capture.artifacts,
                        backup_id=backup_id, created_at=created_at, expires=expires))
                    frozen.require_held()
                    stage.require_held()
                    inspection_time = min(120.0, remaining())
                    verified = await _worker(lambda: verify_backup(stage.path, timeout_seconds=inspection_time))
                    frozen.require_held()
                    stage.require_held()
                    remaining()
                    return receipt(stage.publish(backup_id))

                try:
                    return await self.capture.run(collect, timeout=min(acquisition_timeout, remaining()))
                except asyncio.CancelledError:
                    # Teardown may cancel this owner, not only its passive caller.
                    # Keep the destination guards until the actual capture joins.
                    if self.capture._task is not None:
                        await _join(self.capture._task)
                    raise
        except BaseException as error:
            if stage is not None and stage.published_path is not None and verified is not None:
                raise BackupPublishedError(receipt(stage.published_path)) from error
            raise
