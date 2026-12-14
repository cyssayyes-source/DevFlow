"""Bounded, identity-checked workspace manifest scanner."""

from __future__ import annotations

from pathlib import Path
import stat
from time import monotonic
from typing import Protocol

from devflow.infrastructure.workspace.protection_store import protection_error
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.ports.workspace import FileIdentity
from devflow.workspaces.policy import is_permitted_workspace_path


ManifestFile = tuple[str, str, int, str, str | None, str | None]


class ContentObjectWriter(Protocol):
    def put(self, directory: Path, digest: str, content: bytes) -> None: ...


def _identity_key(identity: FileIdentity | None) -> str | None:
    return None if identity is None else f"{identity.volume}:{identity.file_id}"


class WorkspaceScanner:
    """Capture bounded file states while omitting protected or unsafe entries."""

    def __init__(
        self,
        objects: ContentObjectWriter,
        *,
        exclude_directories: tuple[str, ...] = ("node_modules", "dist", "build", ".venv", "__pycache__"),
        max_entries: int = 20_000,
        max_bytes: int = 128 * 1024 * 1024,
        timeout_seconds: float = 15,
    ) -> None:
        if max_entries <= 0 or max_bytes <= 0 or timeout_seconds <= 0:
            raise ValueError("Workspace scan limits must be positive")
        self.objects = objects
        self.exclude_directories = frozenset(name.casefold() for name in exclude_directories)
        self.max_entries, self.max_bytes, self.timeout_seconds = max_entries, max_bytes, timeout_seconds

    def scan(self, workspace: WindowsWorkspace, directory: Path) -> tuple[list[ManifestFile], dict[str, str]]:
        files: list[ManifestFile] = []
        exclusions: dict[str, str] = {}
        pending = ["."]
        count = size = 0
        deadline = monotonic() + self.timeout_seconds
        while pending:
            parent = pending.pop()
            with workspace.scandir(parent) as entries:
                for name in entries:
                    count += 1
                    if count > self.max_entries or monotonic() > deadline:
                        raise protection_error("PROTECTION_SCAN_LIMIT")
                    path = name if parent == "." else parent + "/" + name
                    if not is_permitted_workspace_path(path):
                        exclusions[path] = "protected"
                        continue
                    info = entries.stat(name)
                    if getattr(info, "st_file_attributes", 0) & 0x400:
                        exclusions[path] = "reparse_point"
                    elif stat.S_ISDIR(info.st_mode):
                        if name.casefold() in self.exclude_directories:
                            exclusions[path] = "generated"
                        else:
                            with workspace.scandir(path) as children:
                                nested = any(child.casefold() == ".git" for child in children)
                            if nested:
                                exclusions[path] = "nested_repository"
                            else:
                                pending.append(path)
                    elif stat.S_ISREG(info.st_mode):
                        if info.st_nlink != 1:
                            exclusions[path] = "hard_link"
                            continue
                        item = workspace.inspect_file(path)
                        snapshot = item.snapshot
                        if item.content is None or snapshot.sha256 is None:
                            raise protection_error("PROTECTION_WORKSPACE_CHANGED")
                        size += len(item.content)
                        if size > self.max_bytes:
                            raise protection_error("PROTECTION_SCAN_LIMIT")
                        self.objects.put(directory, snapshot.sha256, item.content)
                        files.append((
                            path,
                            snapshot.sha256,
                            snapshot.size,
                            snapshot.sha256,
                            _identity_key(snapshot.identity),
                            _identity_key(snapshot.parent_identity),
                        ))
                    else:
                        exclusions[path] = "unsupported_type"
        return sorted(files), exclusions
