"""Verify an existing self-contained package without opening execution owners."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import time
from collections.abc import Iterator

from devflow.agent.graph_documents import decode_graph_document
from devflow.infrastructure.sqlite.database import SqliteDatabase
from devflow.runtime.ports.graph import GraphPosition
from devflow.application.common.errors import MigrationError
from .manifest import (
    ArtifactEntry, BackupManifest, BackupVerificationError, CheckpointReference, MAX_ARTIFACTS,
    MAX_CHECKPOINTS, MAX_MANIFEST_BYTES, MAX_POSITIONS, Migration, PackageFile, PositionReference, RunBoundary, decode_manifest, require,
)

# Pinned saver 3.1.3's persisted layout, also checked by desktop preflight.
# Payloads remain opaque; these SQL declarations do not establish graph compatibility.
_CHECKPOINT_DDL = {
    "checkpoints": """CREATE TABLE checkpoints (
        thread_id TEXT NOT NULL,
        checkpoint_ns TEXT NOT NULL DEFAULT '',
        checkpoint_id TEXT NOT NULL,
        parent_checkpoint_id TEXT,
        type TEXT,
        checkpoint BLOB,
        metadata BLOB,
        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
    )""",
    "writes": """CREATE TABLE writes (
        thread_id TEXT NOT NULL,
        checkpoint_ns TEXT NOT NULL DEFAULT '',
        checkpoint_id TEXT NOT NULL,
        task_id TEXT NOT NULL,
        task_path TEXT NOT NULL DEFAULT '',
        idx INTEGER NOT NULL,
        channel TEXT NOT NULL,
        type TEXT,
        value BLOB,
        PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
    )""",
}


@dataclass(frozen=True, slots=True)
class VerifiedBackup:
    """Observed package consistency, never trusted capture or execution permission."""

    manifest: BackupManifest
    manifest_sha256: str
    checkpoint_rows: int
    write_rows: int


def _signature(info: os.stat_result) -> tuple[int, int, int, int, int]:
    # Windows 3.12 lstat/fstat disagree on deprecated ctime semantics.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink


def _safe(info: os.stat_result, *, directory: bool = False) -> None:
    require(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
            "BACKUP_UNSAFE_PATH")
    require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
            "BACKUP_UNSAFE_PATH")


class _Package:
    def __init__(self, root: Path, deadline: float) -> None:
        self.root = Path(os.path.abspath(root))
        self.deadline = deadline
        self.directories: dict[Path, tuple[int, int]] = {}
        self.files: dict[str, tuple[tuple[int, int, int, int, int], str]] = {}
        for path in (*reversed(self.root.parents), self.root, self.root / "artifacts"):
            info = path.lstat()
            _safe(info, directory=True)
            self.directories[path] = (info.st_dev, info.st_ino)

    def check(self) -> None:
        require(time.monotonic() < self.deadline, "BACKUP_INSPECTION_TIMEOUT")
        for path, identity in self.directories.items():
            info = path.lstat()
            _safe(info, directory=True)
            require((info.st_dev, info.st_ino) == identity, "BACKUP_CHANGED")

    def inventory(self, artifact_paths: set[str]) -> None:
        self.check()
        expected = {"manifest.json", "business.sqlite3", "checkpoints.sqlite3", "artifacts"}
        with os.scandir(self.root) as entries:
            names = set()
            for entry in entries:
                require(entry.name in expected, "BACKUP_UNEXPECTED_FILE")
                _safe((self.root / entry.name).lstat(), directory=entry.name == "artifacts")
                names.add(entry.name)
        require(names == expected, "BACKUP_INCOMPLETE")
        with os.scandir(self.root / "artifacts") as entries:
            names = set()
            for entry in entries:
                require(len(names) < MAX_ARTIFACTS, "BACKUP_PACKAGE_LIMIT")
                _safe((self.root / "artifacts" / entry.name).lstat())
                names.add("artifacts/" + entry.name)
                require("artifacts/" + entry.name in artifact_paths, "BACKUP_UNEXPECTED_FILE")
        require(names == artifact_paths, "BACKUP_INCOMPLETE")

    def read(self, relative: str, maximum: int, *, retain: bool = False) -> tuple[int, str, bytes]:
        self.check()
        path = self.root / relative
        before = path.lstat()
        _safe(before)
        require(before.st_size <= maximum, "BACKUP_FILE_LIMIT")
        digest = hashlib.sha256()
        content = bytearray()
        count = 0
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            _safe(opened)
            require(_signature(before) == _signature(opened), "BACKUP_CHANGED")
            while chunk := stream.read(min(1024 * 1024, maximum - count + 1)):
                count += len(chunk)
                require(count <= maximum, "BACKUP_FILE_LIMIT")
                require(time.monotonic() < self.deadline, "BACKUP_INSPECTION_TIMEOUT")
                digest.update(chunk)
                if retain:
                    content.extend(chunk)
            require(_signature(opened) == _signature(os.fstat(stream.fileno())), "BACKUP_CHANGED")
        require(_signature(before) == _signature(path.lstat()) and count == before.st_size, "BACKUP_CHANGED")
        proof = (_signature(before), digest.hexdigest())
        if relative in self.files:
            require(self.files[relative] == proof, "BACKUP_CHANGED")
        self.files[relative] = proof
        self.check()
        return count, digest.hexdigest(), bytes(content)

    def recheck(self) -> None:
        for name, (signature, _) in tuple(self.files.items()):
            self.read(name, signature[2])


@contextmanager
def _database(package: _Package, name: str) -> Iterator[sqlite3.Connection]:
    # immutable suppresses all WAL/SHM creation for this verified standalone
    # image. Sidecars are forbidden by inventory, and files are hashed again.
    connection = sqlite3.connect((package.root / name).as_uri() + "?mode=ro&immutable=1",
                                 uri=True, isolation_level=None, timeout=0)
    try:
        connection.row_factory = sqlite3.Row
        connection.enable_load_extension(False)
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.set_progress_handler(lambda: int(time.monotonic() >= package.deadline), 1000)
        connection.execute("BEGIN")
        require([tuple(row) for row in connection.execute("PRAGMA integrity_check")] == [("ok",)], "BACKUP_DATABASE_CORRUPT")
        require(connection.execute("PRAGMA foreign_key_check").fetchone() is None, "BACKUP_FOREIGN_KEY")
        yield connection
    finally:
        connection.close()


def _checkpoint_layout(connection: sqlite3.Connection) -> tuple[int, int]:
    require(connection.execute("PRAGMA user_version").fetchone()[0] == 0, "BACKUP_CHECKPOINT_UNSUPPORTED")
    objects = connection.execute("SELECT type,name,tbl_name,sql FROM sqlite_master").fetchmany(5)
    expected = {(name, "table") for name in _CHECKPOINT_DDL}
    expected.update((f"sqlite_autoindex_{name}_1", "index") for name in _CHECKPOINT_DDL)
    require({(row["name"], row["type"]) for row in objects} == expected, "BACKUP_CHECKPOINT_UNSUPPORTED")
    for row in objects:
        if row["type"] == "table":
            require(" ".join(row["sql"].split()) == " ".join(_CHECKPOINT_DDL[row["name"]].split()),
                    "BACKUP_CHECKPOINT_UNSUPPORTED")
        else:
            require(row["sql"] is None and row["name"] == f"sqlite_autoindex_{row['tbl_name']}_1",
                    "BACKUP_CHECKPOINT_UNSUPPORTED")
    counts = tuple(connection.execute(f"SELECT count(*) FROM {name}").fetchone()[0] for name in _CHECKPOINT_DDL)
    require(all(type(count) is int and count <= MAX_CHECKPOINTS for count in counts), "BACKUP_CHECKPOINT_LIMIT")
    require(connection.execute("SELECT 1 FROM writes w LEFT JOIN checkpoints c ON c.thread_id=w.thread_id "
                               "AND c.checkpoint_ns=w.checkpoint_ns AND c.checkpoint_id=w.checkpoint_id "
                               "WHERE c.checkpoint_id IS NULL LIMIT 1").fetchone() is None, "BACKUP_CHECKPOINT_REFERENCE")
    require(connection.execute("SELECT 1 FROM checkpoints c LEFT JOIN checkpoints p ON p.thread_id=c.thread_id "
                               "AND p.checkpoint_ns=c.checkpoint_ns AND p.checkpoint_id=c.parent_checkpoint_id "
                               "WHERE c.parent_checkpoint_id IS NOT NULL AND p.checkpoint_id IS NULL LIMIT 1").fetchone() is None,
            "BACKUP_CHECKPOINT_REFERENCE")
    parents = {(row[0], row[1], row[2]): None if row[3] is None else (row[0], row[1], row[3])
               for row in connection.execute("SELECT thread_id,checkpoint_ns,checkpoint_id,parent_checkpoint_id FROM checkpoints")}
    verified: set[tuple[str, str, str]] = set()
    for key in parents:
        path: set[tuple[str, str, str]] = set()
        current = key
        while current not in verified:
            require(current not in path, "BACKUP_CHECKPOINT_CYCLE")
            path.add(current)
            parent = parents[current]
            if parent is None:
                break
            current = parent
        verified.update(path)
    return int(counts[0]), int(counts[1])


def _position(row: sqlite3.Row, run: sqlite3.Row, checkpoints: sqlite3.Connection) -> PositionReference:
    content = row["position"].encode("utf-8")
    document = decode_graph_document(content, expected_type=GraphPosition)
    require(isinstance(document, GraphPosition), "BACKUP_POSITION_INVALID")
    identity = document.identity
    require((identity.run_id, identity.graph_thread_id, identity.execution_epoch, identity.graph_version,
             identity.state_schema_version) == (run["id"], run["graph_thread_id"], row["execution_epoch"],
                                                run["graph_version"], run["state_schema_version"]), "BACKUP_POSITION_INVALID")
    references = {CheckpointReference("", document.checkpoint_id)}
    references.update(CheckpointReference(task.checkpoint_namespace, task.checkpoint_id) for task in document.tasks)
    references.update(CheckpointReference(wait.checkpoint_namespace, wait.checkpoint_id) for wait in document.waits)
    for reference in references:
        require(checkpoints.execute("SELECT 1 FROM checkpoints WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?",
                                    (identity.graph_thread_id, reference.checkpoint_namespace, reference.checkpoint_id)).fetchone() is not None,
                "BACKUP_CHECKPOINT_REFERENCE")
    return PositionReference(row["id"], hashlib.sha256(content).hexdigest(),
                             tuple(sorted(references, key=lambda item: (item.checkpoint_namespace, item.checkpoint_id))))


def _business(connection: sqlite3.Connection, checkpoints: sqlite3.Connection, manifest: BackupManifest,
              database: SqliteDatabase) -> None:
    actual = database.inspect_migration_history(connection)
    require(tuple(Migration(*row) for row in actual) == manifest.migrations, "BACKUP_MIGRATION_MISMATCH")
    rows = connection.execute("SELECT r.*,c.graph_version,c.state_schema_version FROM runs r "
                              "LEFT JOIN run_configurations c ON c.run_id=r.id ORDER BY r.id").fetchmany(len(manifest.runs) + 1)
    require(len(rows) == len(manifest.runs), "BACKUP_RUN_MISMATCH")
    actual_runs = []
    for row in rows:
        events = connection.execute("SELECT count(*),min(seq),max(seq) FROM run_events WHERE run_id=?", (row["id"],)).fetchone()
        require(tuple(events) == ((0, None, None) if row["last_event_seq"] == 0 else
                                  (row["last_event_seq"], 1, row["last_event_seq"])), "BACKUP_EVENT_BOUNDARY")
        require(connection.execute("SELECT 1 FROM (SELECT run_version,lag(run_version) OVER (ORDER BY seq) AS previous "
            "FROM run_events WHERE run_id=?) WHERE run_version>? OR run_version<previous LIMIT 1",
            (row["id"], row["version"])).fetchone() is None, "BACKUP_EVENT_BOUNDARY")
        segments = connection.execute("SELECT * FROM graph_segments WHERE run_id=? AND position IS NOT NULL ORDER BY id",
                                      (row["id"],)).fetchmany(MAX_POSITIONS + 1)
        require(len(segments) <= MAX_POSITIONS, "BACKUP_POSITION_LIMIT")
        positions = tuple(_position(segment, row, checkpoints) for segment in segments)
        actual_runs.append(RunBoundary(row["id"], row["status"], row["version"], row["last_event_seq"], row["graph_thread_id"],
                                       row["graph_version"], row["state_schema_version"], positions))
    require(tuple(actual_runs) == tuple(sorted(manifest.runs, key=lambda item: item.run_id)), "BACKUP_RUN_MISMATCH")
    threads = {row["graph_thread_id"] for row in rows}
    require(all(row[0] in threads for row in checkpoints.execute("SELECT DISTINCT thread_id FROM checkpoints")),
            "BACKUP_CHECKPOINT_REFERENCE")
    artifacts = connection.execute("SELECT id,run_id AS owner_id,'run' AS owner_kind,classification,size,content_hash,"
                                   "source_artifact_id,projection_rule_version FROM artifacts UNION ALL "
                                   "SELECT id,owner_id,'catalog',classification,size,content_hash,NULL,NULL FROM catalog_artifacts "
                                   "ORDER BY id").fetchmany(MAX_ARTIFACTS + 1)
    require(len(artifacts) <= MAX_ARTIFACTS, "BACKUP_PACKAGE_LIMIT")
    actual_artifacts = tuple(ArtifactEntry(row["id"], f"artifacts/{row['id']}.blob", row["owner_kind"], row["owner_id"],
                                          row["classification"], row["size"], row["content_hash"], row["source_artifact_id"],
                                          row["projection_rule_version"]) for row in artifacts)
    require(actual_artifacts == tuple(sorted(manifest.artifacts, key=lambda item: item.artifact_id)), "BACKUP_ARTIFACT_MISMATCH")


def verify_backup(root: Path, *, timeout_seconds: float = 30.0) -> VerifiedBackup:
    """Inspect local bytes only. No migration, capture, restore or scheduler is run."""
    require(type(timeout_seconds) in (int, float) and 0 < timeout_seconds <= 120, "BACKUP_INSPECTION_LIMIT")
    try:
        package = _Package(root, time.monotonic() + timeout_seconds)
        _, manifest_hash, content = package.read("manifest.json", MAX_MANIFEST_BYTES, retain=True)
        manifest = decode_manifest(content)
        paths = {entry.path for entry in manifest.artifacts}
        package.inventory(paths)
        entries: tuple[PackageFile | ArtifactEntry, ...] = (manifest.business, manifest.checkpoints, *manifest.artifacts)
        for entry in entries:
            size, digest, _ = package.read(entry.path, entry.size_bytes)
            require((size, digest) == (entry.size_bytes, entry.sha256), "BACKUP_CONTENT_MISMATCH")
        with _database(package, manifest.business.path) as business, _database(package, manifest.checkpoints.path) as checkpoints:
            checkpoint_rows, write_rows = _checkpoint_layout(checkpoints)
            _business(business, checkpoints, manifest, SqliteDatabase(package.root / manifest.business.path))
        package.inventory(paths)
        package.recheck()
        return VerifiedBackup(manifest, manifest_hash, checkpoint_rows, write_rows)
    except BackupVerificationError:
        raise
    except (OSError, sqlite3.Error, MigrationError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise BackupVerificationError("BACKUP_INSPECTION_FAILED") from None
