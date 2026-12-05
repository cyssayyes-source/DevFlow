"""Windows file operations using identity-bound handles and denied write sharing."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import re
from typing import Callable, Iterator, cast

from devflow.runtime.ports.workspace import (
    FileIdentity, FileObservation, FileSnapshot, FileWritePlan, FileWriteResult,
    WorkspaceError, WriteEvidenceGuard,
)


_RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9\u00b9\u00b2\u00b3]|LPT[1-9\u00b9\u00b2\u00b3])(?:\.|$)", re.I)
_REPARSE = 0x400


def validate_relative_path(path: str, *, directory: bool = False) -> tuple[str, ...]:
    if directory and path == ".":
        return ()
    if not isinstance(path, str) or not path or len(path) > 1024:
        raise WorkspaceError("PATH_INVALID", "Expected a bounded relative path.")
    parts = tuple(path.split("/"))
    if any(not part or part in {".", ".."} or part[-1:] in {".", " "}
           or _RESERVED.match(part) or any(ord(c) < 32 or c in '<>:"\\|?*' for c in part)
           for part in parts):
        raise WorkspaceError("PATH_INVALID", "Path contains traversal, a device name or an alias.")
    return parts


def decode_text(content: bytes) -> tuple[str, str]:
    if content.startswith(b"\xef\xbb\xbf"):
        encoding, payload = "utf-8-sig", content
    elif content.startswith(b"\xff\xfe"):
        encoding, payload = "utf-16-le", content[2:]
    elif content.startswith(b"\xfe\xff"):
        encoding, payload = "utf-16-be", content[2:]
    else:
        encoding, payload = "utf-8", content
    try:
        text = payload.decode(encoding, errors="strict")
    except UnicodeError as exc:
        raise WorkspaceError("ENCODING_UNSUPPORTED", "File is not supported Unicode text.") from exc
    if "\x00" in text:
        raise WorkspaceError("ENCODING_UNSUPPORTED", "Binary text is unsupported.")
    return text, encoding


class _FileInfo(ctypes.Structure):
    _fields_ = [("attributes", wintypes.DWORD), ("created", wintypes.FILETIME),
                ("accessed", wintypes.FILETIME), ("written", wintypes.FILETIME),
                ("volume", wintypes.DWORD), ("size_high", wintypes.DWORD),
                ("size_low", wintypes.DWORD), ("links", wintypes.DWORD),
                ("index_high", wintypes.DWORD), ("index_low", wintypes.DWORD)]


class WindowsWorkspace:
    def __init__(self, root: str | Path, *, max_file_bytes: int = 8 * 1024 * 1024,
                 write_guard: WriteEvidenceGuard | None = None) -> None:
        if os.name != "nt":
            raise WorkspaceError("EXECUTION_CAPABILITY_UNAVAILABLE", "Windows file handles are required.")
        if not 1 <= max_file_bytes <= 64 * 1024 * 1024:
            raise ValueError("max_file_bytes must be between 1 and 64 MiB")
        self.root = Path(os.path.abspath(root))
        if not re.fullmatch(r"[A-Za-z]:\\", self.root.anchor):
            raise WorkspaceError("EXECUTION_CAPABILITY_UNAVAILABLE", "A local Windows volume is required.")
        self.max_file_bytes = max_file_bytes
        self._write_guard = write_guard
        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                             wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                             wintypes.HANDLE]
        self._kernel.CreateFileW.restype = wintypes.HANDLE
        self._kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(_FileInfo)]
        self._kernel.GetFileInformationByHandle.restype = wintypes.BOOL
        self._kernel.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                          wintypes.LPVOID, wintypes.DWORD]
        self._kernel.SetFileInformationByHandle.restype = wintypes.BOOL
        with self._directory_handles(()) as (_, identity):
            self.root_identity = identity

    def _open(self, path: Path, *, directory: bool = False, write: bool = False,
              create: bool = False, delete: bool = False, on_created: Callable[[], None] | None = None) -> int:
        access = 0x80000000 | (0x40000000 if write else 0) | (0x10000 if delete else 0)
        share = 3 if directory else 1
        flags = 0x00200000 | (0x02000000 if directory else 0)
        handle = cast(int, self._kernel.CreateFileW(str(path), access, share, None, 1 if create else 3, flags, None))
        if handle == ctypes.c_void_p(-1).value:
            error = ctypes.get_last_error()
            if error in (2, 3):
                raise FileNotFoundError(error, "File does not exist", str(path))
            raise WorkspaceError("FILE_ACCESS_CONFLICT", "File cannot be opened with required sharing guarantees.")
        try:
            if create and on_created is not None:
                on_created()
            info = self._info(handle)
            if info.attributes & _REPARSE:
                raise WorkspaceError("PATH_LINK_UNSUPPORTED", "Reparse points are unsupported.")
            if bool(info.attributes & 0x10) != directory:
                raise WorkspaceError("FILE_TYPE_UNSUPPORTED", "Expected an ordinary file or directory.")
            if not directory and info.links != 1:
                raise WorkspaceError("PATH_ALIAS_UNSUPPORTED", "Hard-linked files are unsupported.")
        except BaseException:
            self._kernel.CloseHandle(handle)
            raise
        return handle

    def _info(self, handle: int) -> _FileInfo:
        info = _FileInfo()
        if not self._kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise WorkspaceError("FILE_IDENTITY_UNAVAILABLE", "Cannot read Windows file identity.")
        return info

    def _identity(self, handle: int) -> FileIdentity:
        info = self._info(handle)
        return FileIdentity(info.volume, (info.index_high << 32) | info.index_low)

    @contextmanager
    def _directory_handles(self, parts: tuple[str, ...]) -> Iterator[tuple[Path, FileIdentity]]:
        handles: list[int] = []
        path = Path(self.root.anchor)
        try:
            for component in self.root.parts[1:] + parts:
                self._check_case(path, component, allow_missing=False)
                path = path / component
                handle = self._open(path, directory=True)
                handles.append(handle)
                if path == self.root and hasattr(self, "root_identity"):
                    if self._identity(handle) != self.root_identity:
                        raise WorkspaceError("WORKSPACE_IDENTITY_CHANGED", "Workspace root identity changed.")
            if not handles:
                raise WorkspaceError("PATH_INVALID", "A volume root is not a workspace.")
            yield path, self._identity(handles[-1])
        finally:
            for handle in reversed(handles):
                self._kernel.CloseHandle(handle)

    def _check_case(self, parent: Path, name: str, *, allow_missing: bool = True) -> None:
        found = False
        with os.scandir(parent) as entries:
            for entry in entries:
                if entry.name.casefold() == name.casefold():
                    found = True
                    if entry.name != name:
                        raise WorkspaceError("PATH_ALIAS_UNSUPPORTED", "Use the exact on-disk path spelling.")
        if not found and not allow_missing:
            raise FileNotFoundError(name)
        if not found and os.path.lexists(parent / name):
            raise WorkspaceError("PATH_ALIAS_UNSUPPORTED", "A short-name or other path alias is unsupported.")

    def _read_handle(self, handle: int) -> bytes:
        import msvcrt
        # Duplicate ownership is avoided by transferring the handle to the CRT.
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        with os.fdopen(fd, "rb") as stream:
            info = self._info(handle)
            if ((info.size_high << 32) | info.size_low) > self.max_file_bytes:
                raise WorkspaceError("FILE_TOO_LARGE", "File exceeds the configured byte limit.")
            content = stream.read(self.max_file_bytes + 1)
        if len(content) > self.max_file_bytes:
            raise WorkspaceError("FILE_TOO_LARGE", "File exceeds the configured byte limit.")
        return content

    def inspect_file(self, path: str) -> FileObservation:
        parts = validate_relative_path(path)
        with self._directory_handles(parts[:-1]) as (parent, parent_identity):
            self._check_case(parent, parts[-1])
            try:
                handle = self._open(parent / parts[-1])
            except FileNotFoundError:
                snapshot = FileSnapshot(path, self.root_identity, parent_identity, None, False, None, 0)
                return FileObservation(snapshot, None)
            identity = self._identity(handle)
            content = self._read_handle(handle)
            snapshot = FileSnapshot(path, self.root_identity, parent_identity, identity, True,
                                    hashlib.sha256(content).hexdigest(), len(content))
            return FileObservation(snapshot, content)

    @contextmanager
    def locked_file(self, path: str) -> Iterator[bytes]:
        """Hold a read handle denying writes/deletion while trusted code consumes metadata."""
        import msvcrt
        parts = validate_relative_path(path)
        with self._directory_handles(parts[:-1]) as (parent, _):
            self._check_case(parent, parts[-1], allow_missing=False)
            handle = self._open(parent / parts[-1])
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            with os.fdopen(fd, "rb") as stream:
                content = stream.read(self.max_file_bytes + 1)
                if len(content) > self.max_file_bytes:
                    raise WorkspaceError("FILE_TOO_LARGE", "File exceeds the configured byte limit.")
                yield content

    @contextmanager
    def directory(self, path: str = ".") -> Iterator[Path]:
        parts = validate_relative_path(path, directory=True)
        with self._directory_handles(parts) as (resolved, _):
            yield resolved

    def write_file(self, expected: FileSnapshot, content: bytes | None) -> FileWriteResult:
        if self._write_guard is None:
            raise WorkspaceError("WRITE_EVIDENCE_REQUIRED", "Runtime admission and persisted journal evidence are required.")
        if content is not None:
            if not isinstance(content, bytes) or len(content) > self.max_file_bytes:
                raise WorkspaceError("FILE_TOO_LARGE", "After-image exceeds the configured byte limit.")
            decode_text(content)
        before = self.inspect_file(expected.path)
        if before.snapshot != expected:
            return FileWriteResult("not_applied", before.snapshot, "FILE_PRECONDITION_CHANGED")
        if before.content is not None:
            decode_text(before.content)
        if not expected.exists and content is None:
            raise WorkspaceError("FILE_PRECONDITION_CHANGED", "Cannot delete a missing file.")
        plan = FileWritePlan(expected, hashlib.sha256(content).hexdigest() if content is not None else None,
                             len(content) if content is not None else 0)
        self._write_guard.verify(plan)
        parts = validate_relative_path(expected.path)
        mutated = False
        def mark_created() -> None:
            nonlocal mutated
            mutated = True
        try:
            with self._directory_handles(parts[:-1]) as (parent, parent_identity):
                if expected.root_identity != self.root_identity or parent_identity != expected.parent_identity:
                    return FileWriteResult("not_applied", None, "FILE_PRECONDITION_CHANGED")
                self._check_case(parent, parts[-1])
                handle = self._open(parent / parts[-1], write=True, create=not expected.exists,
                                    delete=content is None, on_created=mark_created)
                import msvcrt
                fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
                with os.fdopen(fd, "r+b") as stream:
                    if expected.exists:
                        current = stream.read(self.max_file_bytes + 1)
                        if self._identity(handle) != expected.identity or hashlib.sha256(current).hexdigest() != expected.sha256:
                            return FileWriteResult("not_applied", None, "FILE_PRECONDITION_CHANGED")
                    mutated = True
                    if content is None:
                        disposition = wintypes.BOOL(True)
                        if not self._kernel.SetFileInformationByHandle(handle, 4, ctypes.byref(disposition), ctypes.sizeof(disposition)):
                            raise WorkspaceError("FILE_WRITE_FAILED", "Cannot mark the file for deletion.")
                    else:
                        stream.seek(0)
                        stream.write(content)
                        stream.truncate()
                        stream.flush()
                        os.fsync(stream.fileno())
            after = self.inspect_file(expected.path).snapshot
            if after.sha256 != plan.after_sha256 or after.exists != (content is not None):
                return FileWriteResult("unknown", after, "FILE_POSTCONDITION_CHANGED")
            return FileWriteResult("applied", after, None)
        except (OSError, WorkspaceError):
            return FileWriteResult("unknown" if mutated else "not_applied", None,
                                   "FILE_WRITE_UNKNOWN" if mutated else "FILE_ACCESS_CONFLICT")
