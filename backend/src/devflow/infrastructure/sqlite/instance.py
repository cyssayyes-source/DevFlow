"""OS lease held before opening business storage or starting a scheduler."""

from __future__ import annotations

import os
import errno
from pathlib import Path
import stat
import sys
from types import TracebackType
from typing import BinaryIO

from devflow.application.common.errors import StorageError


class InstanceAlreadyRunning(StorageError):
    """Another backend owns this application data directory."""


class DataDirectoryLease:
    """The lock file remains in place; only the OS lock establishes ownership."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory).absolute()
        self._file: BinaryIO | None = None

    def __enter__(self) -> DataDirectoryLease:
        if self._file is not None:
            raise StorageError("Data directory lease is already held")
        for path in (*reversed(self.directory.parents), self.directory):
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or (
                getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            ):
                raise StorageError("Application data directory is not a trusted ordinary directory")
        path = self.directory / ".backend.lock"
        if path.exists() or path.is_symlink():
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or (
                getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            ):
                raise StorageError("Application lock file is not an ordinary private file")
        stream = path.open("a+b")
        try:
            stream.seek(0)
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            stream.close()
            if error.errno in (errno.EACCES, errno.EAGAIN):
                raise InstanceAlreadyRunning("Application data directory already has an active backend") from None
            raise StorageError("Application data directory lock is unavailable") from error
        try:
            opened = os.fstat(stream.fileno())
            current = path.lstat()
            if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                    or (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)):
                raise StorageError("Application lock file changed while acquiring ownership")
            if opened.st_size == 0:
                stream.write(b"\0")
                stream.flush()
            self._file = stream
        except BaseException:
            stream.close()
            raise
        return self

    def require_held(self) -> None:
        if self._file is None or self._file.closed:
            raise StorageError("Backend does not hold the data directory lease")
        opened = os.fstat(self._file.fileno())
        try:
            current = (self.directory / ".backend.lock").lstat()
        except OSError as error:
            raise StorageError("Application lock file is unavailable") from error
        if opened.st_nlink != 1 or (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
            raise StorageError("Application lock file identity changed")

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
