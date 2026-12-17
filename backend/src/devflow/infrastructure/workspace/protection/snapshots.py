"""Private checkpoint objects. Git never opens the user's repository."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from devflow.application.workspace_protection.errors import protection_error


class ProtectionObjects:
    def __init__(self, root: Path) -> None:
        self.root = root

    def directory(self, workspace_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", workspace_id):
            raise protection_error("PROTECTION_SCOPE_INVALID")
        directory = self.root / workspace_id
        directory.mkdir(parents=True, exist_ok=True)
        for candidate in (directory, *directory.parents):
            if getattr(candidate.lstat(), "st_file_attributes", 0) & 0x400 or candidate.is_symlink():
                raise protection_error("PROTECTION_STORE_UNSAFE")
        return directory

    def put(self, directory: Path, digest: str, content: bytes) -> None:
        if hashlib.sha256(content).hexdigest() != digest:
            raise protection_error("PROTECTION_STORE_CORRUPT")
        objects = directory / "objects"
        objects.mkdir(exist_ok=True)
        if objects.is_symlink() or getattr(objects.lstat(), "st_file_attributes", 0) & 0x400:
            raise protection_error("PROTECTION_STORE_UNSAFE")
        destination = objects / digest
        if destination.exists():
            self.read(directory, digest, len(content))
            return
        pending = objects / (".pending-" + uuid4().hex)
        try:
            with pending.open("xb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(pending, destination)
        finally:
            pending.unlink(missing_ok=True)

    def read(self, directory: Path, digest: str, size: int) -> bytes:
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise protection_error("PROTECTION_STORE_CORRUPT")
        objects = directory / "objects"
        path = objects / digest
        for candidate in (objects, path):
            info = candidate.lstat()
            if candidate.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                raise protection_error("PROTECTION_STORE_UNSAFE")
        with path.open("rb") as stream:
            data = stream.read(size + 1)
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise protection_error("PROTECTION_STORE_CORRUPT")
        return data

    def prune_unreferenced(self, directory: Path, referenced: frozenset[str]) -> None:
        objects = directory / "objects"
        if not objects.exists():
            return
        info = objects.lstat()
        if objects.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400 or not stat.S_ISDIR(info.st_mode):
            raise protection_error("PROTECTION_STORE_UNSAFE")
        for path in objects.iterdir():
            if not re.fullmatch(r"[0-9a-f]{64}", path.name) or path.name in referenced:
                continue
            item = path.lstat()
            if path.is_symlink() or getattr(item, "st_file_attributes", 0) & 0x400 or not stat.S_ISREG(item.st_mode):
                raise protection_error("PROTECTION_STORE_UNSAFE")
            path.unlink()
