"""Windows file operations rooted in retained parent handles."""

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


class _UnicodeString(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("maximum", ctypes.c_ushort), ("buffer", ctypes.c_void_p)]


class _ObjectAttributes(ctypes.Structure):
    _fields_ = [("length", wintypes.ULONG), ("root", wintypes.HANDLE),
                ("name", ctypes.POINTER(_UnicodeString)), ("attributes", wintypes.ULONG),
                ("descriptor", ctypes.c_void_p), ("qos", ctypes.c_void_p)]


class _IoStatus(ctypes.Structure):
    _fields_ = [("status", ctypes.c_void_p), ("information", ctypes.c_size_t)]


class _DirectoryInfo(ctypes.Structure):
    _fields_ = [("next", wintypes.DWORD), ("index", wintypes.DWORD),
                ("created", ctypes.c_int64), ("accessed", ctypes.c_int64),
                ("written", ctypes.c_int64), ("changed", ctypes.c_int64),
                ("size", ctypes.c_int64), ("allocation", ctypes.c_int64),
                ("attributes", wintypes.DWORD), ("name_length", wintypes.DWORD),
                ("ea_size", wintypes.DWORD), ("short_length", ctypes.c_byte),
                ("short_name", wintypes.WCHAR * 12), ("file_id", ctypes.c_int64),
                ("name", wintypes.WCHAR * 1)]


class DirectoryScan:
    """Names and explicit metadata reads scoped to one held directory."""

    def __init__(self, names: Iterator[str], stat: Callable[[str], os.stat_result]) -> None:
        self._names = names
        self.stat = stat

    def __iter__(self) -> Iterator[str]:
        return self._names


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
        self._kernel.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                            wintypes.LPVOID, wintypes.DWORD]
        self._kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
        self._kernel.GetCurrentProcess.restype = wintypes.HANDLE
        self._kernel.DuplicateHandle.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
                                                ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD,
                                                wintypes.BOOL, wintypes.DWORD]
        self._kernel.DuplicateHandle.restype = wintypes.BOOL
        self._nt = ctypes.WinDLL("ntdll", use_last_error=True)
        self._nt.NtCreateFile.argtypes = [ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD,
            ctypes.POINTER(_ObjectAttributes), ctypes.POINTER(_IoStatus), ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        self._nt.NtCreateFile.restype = wintypes.LONG
        self._nt.RtlNtStatusToDosError.argtypes = [wintypes.LONG]
        self._nt.RtlNtStatusToDosError.restype = wintypes.ULONG
        with self._directory_handles(()) as (_, identity, _):
            self.root_identity = identity

    def _open(self, path: Path, *, directory: bool = False, write: bool = False,
              create: bool = False, delete: bool = False, on_created: Callable[[], None] | None = None,
              parent: int | None = None, metadata: bool = False) -> int:
        access = (0x80 if metadata else 0x80000000) | (0x40000000 if write else 0) | (0x10000 if delete else 0)
        share = 3 if directory or metadata else 1
        error = 0
        if parent is None:
            if path != Path(self.root.anchor):
                raise WorkspaceError("PATH_INVALID", "A parent handle is required.")
            handle = cast(int, self._kernel.CreateFileW(str(path), access, share, None, 3, 0x02200000, None))
            if handle == ctypes.c_void_p(-1).value:
                error = ctypes.get_last_error()
        else:
            try:
                length = len(path.name.encode("utf-16-le"))
            except UnicodeEncodeError as exc:
                raise WorkspaceError("PATH_INVALID", "Invalid native path name.") from exc
            if not length or length + 2 > 65535:
                raise WorkspaceError("PATH_INVALID", "Native path name exceeds its bound.")
            buffer = ctypes.create_unicode_buffer(path.name)
            name = _UnicodeString(length, length + 2, ctypes.cast(buffer, ctypes.c_void_p))
            attributes = _ObjectAttributes(ctypes.sizeof(_ObjectAttributes), parent, ctypes.pointer(name),
                                          0x1040, None, None)
            opened, status = wintypes.HANDLE(), _IoStatus()
            options = 0x200000 | 0x20 | (0x1 if directory else 0 if metadata else 0x40)
            result = self._nt.NtCreateFile(ctypes.byref(opened), access | 0x100000, ctypes.byref(attributes),
                ctypes.byref(status), None, 0x80, share, 2 if create else 1, options, None, 0)
            if result < 0:
                error = self._nt.RtlNtStatusToDosError(result)
            handle = cast(int, opened.value)
        if error:
            if error in (2, 3):
                raise FileNotFoundError(error, "File does not exist", str(path))
            raise WorkspaceError("FILE_ACCESS_CONFLICT", "File cannot be opened with required sharing guarantees.")
        if not handle:
            raise WorkspaceError("FILE_IDENTITY_UNAVAILABLE", "Native file handle is unavailable.")
        try:
            if create and on_created is not None:
                on_created()
            info = self._info(handle)
            if not metadata and info.attributes & _REPARSE:
                raise WorkspaceError("PATH_LINK_UNSUPPORTED", "Reparse points are unsupported.")
            if not metadata and bool(info.attributes & 0x10) != directory:
                raise WorkspaceError("FILE_TYPE_UNSUPPORTED", "Expected an ordinary file or directory.")
            if not metadata and not directory and info.links != 1:
                raise WorkspaceError("PATH_ALIAS_UNSUPPORTED", "Hard-linked files are unsupported.")
            if parent is not None:
                self._check_name(handle, path.name)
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
    def _directory_handles(self, parts: tuple[str, ...]) -> Iterator[tuple[Path, FileIdentity, int]]:
        handles: list[int] = []
        path = Path(self.root.anchor)
        try:
            handles.append(self._open(path, directory=True))
            for component in self.root.parts[1:] + parts:
                path = path / component
                handle = self._open(path, directory=True, parent=handles[-1])
                handles.append(handle)
                if path == self.root and hasattr(self, "root_identity"):
                    if self._identity(handle) != self.root_identity:
                        raise WorkspaceError("WORKSPACE_IDENTITY_CHANGED", "Workspace root identity changed.")
            if len(handles) == 1:
                raise WorkspaceError("PATH_INVALID", "A volume root is not a workspace.")
            yield path, self._identity(handles[-1]), handles[-1]
        finally:
            for handle in reversed(handles):
                self._kernel.CloseHandle(handle)

    def _check_name(self, handle: int, name: str) -> None:
        buffer = ctypes.create_string_buffer(65544)
        if not self._kernel.GetFileInformationByHandleEx(handle, 2, buffer, len(buffer)):
            raise WorkspaceError("FILE_IDENTITY_UNAVAILABLE", "Cannot verify the opened file name.")
        length = wintypes.DWORD.from_buffer(buffer).value
        if length > len(buffer) - 4 or length % 2:
            raise WorkspaceError("FILE_IDENTITY_UNAVAILABLE", "Invalid opened file name.")
        actual = buffer.raw[4:4 + length].decode("utf-16-le", errors="strict")
        if actual.rsplit("\\", 1)[-1] != name:
            raise WorkspaceError("PATH_ALIAS_UNSUPPORTED", "Use the exact on-disk path spelling.")

    def _stat_handle(self, handle: int) -> os.stat_result:
        import msvcrt
        duplicate = wintypes.HANDLE()
        process = self._kernel.GetCurrentProcess()
        if not self._kernel.DuplicateHandle(process, handle, process, ctypes.byref(duplicate), 0, False, 2):
            raise WorkspaceError("FILE_IDENTITY_UNAVAILABLE", "Cannot retain the metadata handle.")
        owned = cast(int, duplicate.value)
        try:
            fd = msvcrt.open_osfhandle(owned, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            self._kernel.CloseHandle(owned)
            raise
        try:
            return os.fstat(fd)
        finally:
            os.close(fd)

    def stat(self, path: str = ".") -> os.stat_result:
        parts = validate_relative_path(path, directory=True)
        with self._directory_handles(parts[:-1]) as (parent, _, handle):
            if not parts:
                return self._stat_handle(handle)
            child = self._open(parent / parts[-1], parent=handle, metadata=True)
            try:
                return self._stat_handle(child)
            finally:
                self._kernel.CloseHandle(child)

    def _names(self, handle: int) -> Iterator[str]:
        buffer = ctypes.create_string_buffer(65536)
        restart = True
        while True:
            if not self._kernel.GetFileInformationByHandleEx(handle, 11 if restart else 10, buffer, len(buffer)):
                if ctypes.get_last_error() == 18:
                    return
                raise WorkspaceError("FILE_ACCESS_CONFLICT", "Cannot enumerate the held directory.")
            restart = False
            offset = 0
            while True:
                if offset + ctypes.sizeof(_DirectoryInfo) > len(buffer):
                    raise WorkspaceError("FILE_IDENTITY_UNAVAILABLE", "Invalid directory entry.")
                entry = _DirectoryInfo.from_buffer(buffer, offset)
                begin = offset + _DirectoryInfo.name.offset
                end = begin + entry.name_length
                if not entry.name_length or entry.name_length % 2 or end > len(buffer):
                    raise WorkspaceError("FILE_IDENTITY_UNAVAILABLE", "Invalid directory name.")
                name = buffer.raw[begin:end].decode("utf-16-le", errors="strict")
                if name not in {".", ".."}:
                    validate_relative_path(name)
                    yield name
                if not entry.next:
                    break
                if entry.next < end - offset or entry.next % 8:
                    raise WorkspaceError("FILE_IDENTITY_UNAVAILABLE", "Invalid directory entry offset.")
                offset += entry.next

    @contextmanager
    def scandir(self, path: str = ".") -> Iterator[DirectoryScan]:
        parts = validate_relative_path(path, directory=True)
        with self._directory_handles(parts) as (parent, _, handle):
            active = True
            def check() -> None:
                if not active:
                    raise WorkspaceError("FILE_ACCESS_CONFLICT", "Directory observation has ended.")
            def information(name: str) -> os.stat_result:
                check()
                if len(validate_relative_path(name)) != 1:
                    raise WorkspaceError("PATH_INVALID", "Expected one directory entry name.")
                child = self._open(parent / name, parent=handle, metadata=True)
                try:
                    return self._stat_handle(child)
                finally:
                    self._kernel.CloseHandle(child)
            def entries() -> Iterator[str]:
                names = self._names(handle)
                while True:
                    check()
                    name = next(names, None)
                    if name is None:
                        return
                    yield name
            try:
                yield DirectoryScan(entries(), information)
            finally:
                active = False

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
        with self._directory_handles(parts[:-1]) as (parent, parent_identity, parent_handle):
            try:
                handle = self._open(parent / parts[-1], parent=parent_handle)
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
        with self._directory_handles(parts[:-1]) as (parent, _, parent_handle):
            handle = self._open(parent / parts[-1], parent=parent_handle)
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            with os.fdopen(fd, "rb") as stream:
                content = stream.read(self.max_file_bytes + 1)
                if len(content) > self.max_file_bytes:
                    raise WorkspaceError("FILE_TOO_LARGE", "File exceeds the configured byte limit.")
                yield content

    @contextmanager
    def directory(self, path: str = ".") -> Iterator[Path]:
        parts = validate_relative_path(path, directory=True)
        with self._directory_handles(parts) as (resolved, _, _):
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
            with self._directory_handles(parts[:-1]) as (parent, parent_identity, parent_handle):
                if expected.root_identity != self.root_identity or parent_identity != expected.parent_identity:
                    return FileWriteResult("not_applied", None, "FILE_PRECONDITION_CHANGED")
                handle = self._open(parent / parts[-1], write=True, create=not expected.exists,
                                    delete=content is None, on_created=mark_created, parent=parent_handle)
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
