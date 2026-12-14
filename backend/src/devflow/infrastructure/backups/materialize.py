"""Build a closed manifest and registered artifact copy in a private stage.

The caller retains the original whole-runtime freeze and destination directory
capability. This module neither publishes a backup nor grants recovery authority.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import time
from typing import cast

from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.backups.manifest import (
    ArtifactEntry, BackupManifest, MAX_ARTIFACTS, MAX_DATABASE_BYTES,
    MAX_PACKAGE_BYTES, MAX_POSITIONS, MAX_RUNS, Migration, PackageFile,
    RunBoundary, BackupVerificationError, encode_manifest,
)
from devflow.infrastructure.backups.verify import _position
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.artifacts import ArtifactClassification, ArtifactRecord, ArtifactRef, CatalogArtifactRecord
from devflow.application.common.errors import MigrationError, StorageError


class BackupMaterializationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class _Inventory:
    migrations: tuple[Migration, ...]
    runs: tuple[RunBoundary, ...]
    artifacts: tuple[ArtifactEntry, ...]


def _deadline(expires: float) -> None:
    if time.monotonic() >= expires:
        raise BackupMaterializationError("BACKUP_COPY_TIMEOUT")


def _ordinary(info: os.stat_result) -> bool:
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not getattr(info, "st_file_attributes", 0) & 0x400)


def _file(root: Path, name: str, expires: float) -> PackageFile:
    path = root / name
    before = path.lstat()
    if not _ordinary(before) or not 512 <= before.st_size <= MAX_DATABASE_BYTES:
        raise BackupMaterializationError("BACKUP_DATABASE_LIMIT")
    sha256 = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise BackupMaterializationError("BACKUP_STAGE_CHANGED")
        while chunk := stream.read(1024 * 1024):
            _deadline(expires)
            total += len(chunk)
            if total > before.st_size:
                raise BackupMaterializationError("BACKUP_STAGE_CHANGED")
            sha256.update(chunk)
        after = os.fstat(stream.fileno())
    current = path.lstat()
    if (not _ordinary(after) or not _ordinary(current) or total != before.st_size
            or (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns)
            != (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            or after.st_mtime_ns != before.st_mtime_ns):
        raise BackupMaterializationError("BACKUP_STAGE_CHANGED")
    return PackageFile(name, total, sha256.hexdigest())


def _connect(path: Path, expires: float) -> sqlite3.Connection:
    connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, isolation_level=None)
    try:
        connection.row_factory = sqlite3.Row
        connection.enable_load_extension(False)
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.set_progress_handler(lambda: int(time.monotonic() >= expires), 1000)
        return connection
    except BaseException:
        connection.close()
        raise


def _inventory(root: Path, expires: float) -> _Inventory:
    with closing(_connect(root / "business.sqlite3", expires)) as business, \
            closing(_connect(root / "checkpoints.sqlite3", expires)) as checkpoints:
        migrations = tuple(Migration(*row) for row in SqliteDatabase(root / "business.sqlite3").inspect_migration_history(business))
        rows = business.execute("SELECT r.*,c.graph_version,c.state_schema_version FROM runs r "
            "LEFT JOIN run_configurations c ON c.run_id=r.id ORDER BY r.id").fetchmany(MAX_RUNS + 1)
        if len(rows) > MAX_RUNS:
            raise BackupMaterializationError("BACKUP_RUN_LIMIT")
        runs = []
        remaining = MAX_POSITIONS
        for row in rows:
            _deadline(expires)
            segments = business.execute("SELECT * FROM graph_segments WHERE run_id=? AND position IS NOT NULL ORDER BY id",
                                        (row["id"],)).fetchmany(remaining + 1)
            remaining -= len(segments)
            if remaining < 0:
                raise BackupMaterializationError("BACKUP_POSITION_LIMIT")
            runs.append(RunBoundary(row["id"], row["status"], row["version"], row["last_event_seq"], row["graph_thread_id"],
                row["graph_version"], row["state_schema_version"], tuple(_position(item, row, checkpoints) for item in segments)))
        artifacts = business.execute("SELECT id,run_id AS owner_id,'run' AS owner_kind,classification,size,content_hash,"
            "source_artifact_id,projection_rule_version FROM artifacts UNION ALL "
            "SELECT id,owner_id,'catalog',classification,size,content_hash,NULL,NULL FROM catalog_artifacts ORDER BY id"
            ).fetchmany(MAX_ARTIFACTS + 1)
        if len(artifacts) > MAX_ARTIFACTS:
            raise BackupMaterializationError("BACKUP_ARTIFACT_LIMIT")
        entries = tuple(ArtifactEntry(row["id"], f"artifacts/{row['id']}.blob", row["owner_kind"], row["owner_id"],
            row["classification"], row["size"], row["content_hash"], row["source_artifact_id"], row["projection_rule_version"])
            for row in artifacts)
        return _Inventory(migrations, tuple(runs), entries)


def _write_new(path: Path, content: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
        opened, current = os.fstat(stream.fileno()), path.lstat()
        if (not _ordinary(opened) or not _ordinary(current)
                or (opened.st_dev, opened.st_ino, opened.st_size)
                != (current.st_dev, current.st_ino, len(content))):
            raise BackupMaterializationError("BACKUP_STAGE_CHANGED")


def materialize_backup(root: Path, store: LocalArtifactStore, *, backup_id: str,
                       created_at: str, expires: float) -> BackupManifest:
    """Copy only registered originals and projections, then write manifest last."""
    try:
        return _materialize_backup(root, store, backup_id=backup_id, created_at=created_at, expires=expires)
    except (OSError, sqlite3.Error, BackupVerificationError, MigrationError) as error:
        # These failures concern copied stage data. Source artifact reads already
        # raise ArtifactError, which the runtime handles as a source-health fault.
        raise BackupMaterializationError("BACKUP_STAGE_MATERIALIZATION_FAILED") from error


def _materialize_backup(root: Path, store: LocalArtifactStore, *, backup_id: str,
                        created_at: str, expires: float) -> BackupManifest:
    _deadline(expires)
    business = _file(root, "business.sqlite3", expires)
    checkpoints = _file(root, "checkpoints.sqlite3", expires)
    inventory = _inventory(root, expires)
    manifest = BackupManifest(1, backup_id, created_at, business, checkpoints, inventory.migrations,
        "langgraph-checkpoint-sqlite", "3.1.3", "devflow.checkpoints.sqlite.v1", inventory.runs, inventory.artifacts)
    content = encode_manifest(manifest)
    total = business.size_bytes + checkpoints.size_bytes
    for entry in inventory.artifacts:
        _deadline(expires)
        reference = ArtifactRef(entry.artifact_id, entry.sha256, entry.size_bytes,
                               cast(ArtifactClassification, entry.classification))
        try:
            if entry.owner_kind == "catalog":
                registry = store._catalog_registry
                if registry is None:
                    raise BackupMaterializationError("BACKUP_CATALOG_REGISTRY_REQUIRED")
                catalog = registry.get_catalog_artifact(entry.artifact_id)
                if catalog is None or catalog != CatalogArtifactRecord(entry.owner_id, reference):
                    raise BackupMaterializationError("BACKUP_COPIED_ARTIFACT_MISMATCH")
                data = store.read_catalog(catalog.reference, owner_id=catalog.owner_id)
            else:
                record = store._registry.get_artifact(entry.artifact_id)
                if record is None or record != ArtifactRecord(entry.owner_id, reference, entry.source_artifact_id,
                                            entry.projection_rule_version):
                    raise BackupMaterializationError("BACKUP_COPIED_ARTIFACT_MISMATCH")
                data = store.read_internal(record.reference, run_id=record.run_id)
        except (sqlite3.Error, OSError, ValueError) as error:
            raise StorageError("BACKUP_SOURCE_ARTIFACT_READ_FAILED") from error
        total += len(data)
        if total > MAX_PACKAGE_BYTES:
            raise BackupMaterializationError("BACKUP_PACKAGE_LIMIT")
        _write_new(root / entry.path, data)
    _deadline(expires)
    _write_new(root / "manifest.json", content)
    return manifest
