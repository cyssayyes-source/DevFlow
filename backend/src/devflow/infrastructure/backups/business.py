"""Bounded business SQLite copy under an original live in-process write freeze.

The caller retains execution retirement, its data-directory lease and trusted
staging ownership. Path checks detect substitution; they are not an OS directory
lease or protection against arbitrary same-user filesystem interference.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import math
import os
from pathlib import Path
import sqlite3
import stat
import time
from typing import TypeVar

from devflow.infrastructure.sqlite.database import SqliteDatabase
from devflow.infrastructure.write_barrier import WriteFreeze, storage_write_barrier
from devflow.application.common.errors import StorageError, WriteBarrierError

from .manifest import MAX_DATABASE_BYTES


T = TypeVar("T")
_SIDECARS = ("-wal", "-shm", "-journal")
_PAGES_PER_STEP = 128


class BackupExportError(RuntimeError):
    """Export prerequisites, capacity or destination IO failed; source may be healthy."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class _Budget:
    def __init__(self, freeze: WriteFreeze, timeout: float) -> None:
        self.freeze = freeze
        self.deadline = time.monotonic() + timeout
        self.failure: BackupExportError | None = None

    def check(self) -> None:
        if self.failure is not None:
            raise self.failure
        if time.monotonic() >= self.deadline:
            raise BackupExportError("BACKUP_EXPORT_TIMEOUT")
        try:
            self.freeze.require_held()
        except WriteBarrierError as error:
            raise BackupExportError("BACKUP_FREEZE_NOT_HELD") from error

    def progress(self) -> int:
        try:
            self.check()
        except BackupExportError as error:
            self.failure = error
            return 1
        return 0

    def raise_interruption(self, error: BaseException) -> None:
        if (isinstance(error, sqlite3.Error) and getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT
                and self.failure is not None):
            raise self.failure from error


def _source_call(budget: _Budget, action: Callable[[], T], *, diagnostic: bool = False) -> T:
    if not diagnostic:
        budget.check()
    try:
        result = action()
    except (sqlite3.Error, OSError) as error:
        budget.raise_interruption(error)
        raise StorageError("BACKUP_SOURCE_READ_FAILED") from error
    return result


def _target_call(budget: _Budget, action: Callable[[], T]) -> T:
    budget.check()
    try:
        result = action()
    except (sqlite3.Error, OSError) as error:
        budget.raise_interruption(error)
        raise BackupExportError("BACKUP_TARGET_IO_FAILED") from error
    return result


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _regular(info: os.stat_result) -> bool:
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not getattr(info, "st_file_attributes", 0) & 0x400)


def _canonical(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


class _File:
    def __init__(self, path: Path, *, source: bool) -> None:
        self.path, self.source = path, source
        self.directories: dict[Path, tuple[int, int]] = {}
        if (not isinstance(path, Path) or not path.is_absolute() or not path.name
                or len(str(path)) > 32760 or len(path.parts) > 256 or ".." in path.parts
                or "\0" in str(path)):
            self.reject("PATH_INVALID")
        if os.name == "nt" and (len(path.drive) != 2 or path.drive[1] != ":"
                or any(part.endswith((" ", ".")) or any(c in part for c in ':<>|?*') for part in path.parts[1:])):
            self.reject("PATH_INVALID")
        self.directories = {parent: self.directory(parent) for parent in reversed(path.parents)}

    def reject(self, reason: str) -> None:
        if self.source:
            raise StorageError("BACKUP_SOURCE_" + reason)
        raise BackupExportError("BACKUP_TARGET_" + reason)

    def directory(self, path: Path) -> tuple[int, int]:
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & 0x400):
            self.reject("UNSAFE_PATH")
        return _identity(info)

    def check(self, descriptor: int) -> None:
        for path, identity in self.directories.items():
            if self.directory(path) != identity:
                self.reject("IDENTITY_CHANGED")
        opened, current = os.fstat(descriptor), self.path.lstat()
        if not _regular(opened) or not _regular(current) or _identity(opened) != _identity(current):
            self.reject("IDENTITY_CHANGED")
        if opened.st_size > MAX_DATABASE_BYTES:
            raise BackupExportError("BACKUP_DATABASE_LIMIT")
        if self.source:
            for suffix in _SIDECARS:
                sidecar = Path(str(self.path) + suffix)
                if os.path.lexists(sidecar) and not _regular(sidecar.lstat()):
                    self.reject("UNSAFE_SIDECAR")

    def absent_sidecars(self) -> None:
        if any(os.path.lexists(str(self.path) + suffix) for suffix in _SIDECARS):
            raise BackupExportError("BACKUP_TARGET_SIDECAR_EXISTS")


def _main(connection: sqlite3.Connection, path: Path, *, source: bool) -> None:
    rows = connection.execute("PRAGMA database_list").fetchall()
    main = [row for row in rows if row[1] == "main"]
    # quick_check may initialize SQLite's empty internal temp database.
    if (len(main) != 1 or _canonical(Path(main[0][2])) != _canonical(path)
            or any(row[1] != "main" and (row[1] != "temp" or row[2] != "") for row in rows)):
        if source:
            raise StorageError("BACKUP_SOURCE_CONNECTION_MISMATCH")
        raise BackupExportError("BACKUP_TARGET_CONNECTION_MISMATCH")


def _close(action: Callable[[], None], *, source: bool) -> None:
    try:
        action()
    except (OSError, sqlite3.Error) as error:
        if source:
            raise StorageError("BACKUP_SOURCE_CLOSE_FAILED") from error
        raise BackupExportError("BACKUP_TARGET_CLOSE_FAILED") from error


@contextmanager
def _resources() -> Iterator[Callable[[Callable[[], None], bool], None]]:
    callbacks: list[tuple[Callable[[], None], bool]] = []
    errors: list[BaseException] = []

    def register(action: Callable[[], None], source: bool) -> None:
        callbacks.append((action, source))

    try:
        yield register
    except BaseException as error:
        errors.append(error)
    # Source health takes priority, but every original resource still closes.
    for action, source in reversed(callbacks):
        try:
            _close(action, source=source)
        except BaseException as error:
            errors.append(error)
    if errors:
        primary = next((recorded for recorded in errors if isinstance(recorded, StorageError)), errors[0])
        for secondary in errors:
            if secondary is not primary:
                primary.add_note(f"Additional backup failure: {type(secondary).__name__}: {secondary}")
        raise primary


def _source_connection(path: Path) -> sqlite3.Connection:
    # immutable=1 would ignore committed WAL pages. The actual source is mode=ro.
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None, timeout=0)


def _integrity(connection: sqlite3.Connection, *, source: bool) -> None:
    reason = None
    if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        reason = "DATABASE_CORRUPT"
    elif connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        reason = "FOREIGN_KEY"
    if reason is not None:
        if source:
            raise StorageError("BACKUP_SOURCE_" + reason)
        raise BackupExportError("BACKUP_TARGET_" + reason)


def backup_business(database: SqliteDatabase, freeze: WriteFreeze, target: Path,
                    *, timeout_seconds: float = 30.0) -> None:
    """Copy a current committed source; retain any failed target for inspection.

    The synchronous caller must join this worker before releasing ``freeze``.
    No source checkpoint, journal-mode change or migration is performed. SQLite
    may maintain its normal WAL reader bookkeeping; immutable mode is unsafe for
    this live source. This primitive does not publish or certify a whole backup.
    """
    if type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 60:
        raise ValueError("Backup timeout must be in (0, 60]")
    if not isinstance(database, SqliteDatabase) or type(freeze) is not WriteFreeze:
        raise BackupExportError("BACKUP_FREEZE_REQUIRED")
    if (freeze._barrier is not database.write_barrier
            or database.write_barrier is not storage_write_barrier(database.path)
            or _canonical(database.path) != _canonical(database.write_barrier.path)):
        raise BackupExportError("BACKUP_FREEZE_MISMATCH")
    budget = _Budget(freeze, timeout_seconds)
    budget.check()
    source_file = _source_call(budget, lambda: _File(database.path, source=True))
    target_file = _target_call(budget, lambda: _File(target, source=False))
    _target_call(budget, target_file.absent_sidecars)
    with _resources() as register_close:
        source_fd = _source_call(budget, lambda: os.open(database.path, os.O_RDONLY | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0)))
        register_close(lambda: os.close(source_fd), True)
        _source_call(budget, lambda: source_file.check(source_fd))
        source = _source_call(budget, lambda: _source_connection(database.path))
        register_close(source.close, True)
        source.set_progress_handler(budget.progress, 1000)
        _source_call(budget, lambda: _main(source, database.path, source=True))
        _source_call(budget, lambda: source.execute("PRAGMA query_only=ON"))
        _source_call(budget, lambda: source.execute("PRAGMA trusted_schema=OFF"))
        _source_call(budget, lambda: source.execute("BEGIN"))
        page_size = _source_call(budget, lambda: source.execute("PRAGMA page_size").fetchone()[0])
        page_count = _source_call(budget, lambda: source.execute("PRAGMA page_count").fetchone()[0])
        if (type(page_size) is not int or type(page_count) is not int or page_size < 512
                or page_size > 65536 or page_size & (page_size - 1) or page_count < 1):
            raise StorageError("BACKUP_SOURCE_PAGE_LAYOUT_INVALID")
        if page_count * page_size > MAX_DATABASE_BYTES:
            raise BackupExportError("BACKUP_DATABASE_LIMIT")
        _source_call(budget, lambda: database.inspect_migration_history(source))
        _source_call(budget, lambda: _integrity(source, source=True))
        _source_call(budget, lambda: source_file.check(source_fd))
        _target_call(budget, target_file.absent_sidecars)
        descriptor = _target_call(budget, lambda: os.open(target, os.O_RDWR | os.O_CREAT | os.O_EXCL
            | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0), 0o600))
        register_close(lambda: os.close(descriptor), False)
        _target_call(budget, lambda: target_file.check(descriptor))
        destination = _target_call(budget, lambda: sqlite3.connect(target.as_uri() + "?mode=rw", uri=True,
            isolation_level=None, timeout=0))
        register_close(destination.close, False)
        destination.set_progress_handler(budget.progress, 1000)
        _target_call(budget, lambda: _main(destination, target, source=False))
        _target_call(budget, lambda: destination.execute("PRAGMA synchronous=FULL"))

        def progress(status: int, remaining: int, total: int) -> None:
            budget.check()
            if total * page_size > MAX_DATABASE_BYTES:
                raise BackupExportError("BACKUP_DATABASE_LIMIT")
            if total and total != page_count:
                raise StorageError("BACKUP_SOURCE_CHANGED")
            _source_call(budget, lambda: source_file.check(source_fd))
            _target_call(budget, lambda: target_file.check(descriptor))

        try:
            source.backup(destination, pages=_PAGES_PER_STEP, progress=progress, sleep=0.01)
        except sqlite3.Error as error:
            budget.raise_interruption(error)
            # sqlite3 exposes one backup error, not which connection failed.
            # Inspect source health even if the failed call crossed its deadline;
            # its progress handler still bounds SQL diagnostic work.
            try:
                _source_call(budget, lambda: source_file.check(source_fd), diagnostic=True)
                _source_call(budget, lambda: _integrity(source, source=True), diagnostic=True)
            except BackupExportError as diagnostic:
                failure = BackupExportError("BACKUP_COPY_FAILED")
                failure.add_note(f"Source diagnosis incomplete: {diagnostic.code}")
                raise failure from error
            raise BackupExportError("BACKUP_COPY_FAILED") from error
        if _target_call(budget, lambda: destination.execute("PRAGMA journal_mode=DELETE").fetchone()[0]) != "delete":
            raise BackupExportError("BACKUP_TARGET_NOT_STANDALONE")
        _target_call(budget, lambda: _integrity(destination, source=False))
        _target_call(budget, destination.close)
        _target_call(budget, target_file.absent_sidecars)
        _target_call(budget, lambda: target_file.check(descriptor))
        _target_call(budget, lambda: os.fsync(descriptor))
        _source_call(budget, lambda: _main(source, database.path, source=True))
        _source_call(budget, lambda: source_file.check(source_fd))
        budget.check()
