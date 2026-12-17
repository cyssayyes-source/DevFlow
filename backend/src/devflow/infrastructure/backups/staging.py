"""Retained Windows staging handles and same-parent no-replace publication.

The protected ACL is a same-user boundary, not immunity to hostile same-user
tampering. SQLite and the checkpoint backup still use paths. Detected changes
fail closed; failed directories remain in place. Rename visibility does not
establish power-loss durability of the destination directory entry.
"""

from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any, Iterator

from devflow.application.common.errors import PrivateDirectoryError
from devflow.infrastructure.private_directory import (
    _IoStatus, _ObjectAttributes, _UnicodeString,
    _WindowsSecurity, _path,
)


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    prefix + str(number) for prefix in ("COM", "LPT") for number in range(1, 10)
}


def _name(value: str) -> str:
    if type(value) is not str or _ID.fullmatch(value) is None or value.upper() in _DEVICES:
        raise PrivateDirectoryError("BACKUP_STAGE_INVALID_NAME")
    return value


class _RenameInformation(ctypes.Structure):
    _fields_ = [("replace", ctypes.c_ubyte), ("root", wintypes.HANDLE),
                ("name_length", wintypes.ULONG), ("name", wintypes.WCHAR * 1)]


class _StageNative(_WindowsSecurity):
    def __init__(self) -> None:
        super().__init__()
        signatures: tuple[tuple[Any, str, list[Any], Any], ...] = (
            (self.ntdll, "NtSetInformationFile", [wintypes.HANDLE, ctypes.POINTER(_IoStatus),
                ctypes.c_void_p, wintypes.ULONG, ctypes.c_int], wintypes.LONG),
            (self.advapi, "ConvertSecurityDescriptorToStringSecurityDescriptorW", [ctypes.c_void_p,
                wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(wintypes.ULONG)], wintypes.BOOL),
        )
        for library, name, arguments, result in signatures:
            function = getattr(library, name)
            function.argtypes, function.restype = arguments, result

    def open_root(self, path: Path, *, share: int = 3) -> int:
        handle = self.kernel.CreateFileW(str(path), 0x1 | 0x80 | 0x20000, share,
                                        None, 3, 0x02000000 | 0x00200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise PrivateDirectoryError(f"BACKUP_STAGE_OPEN_FAILED_{ctypes.get_last_error()}")
        return int(handle)

    def open_relative(self, parent: int, name: str, *, create: bool = False,
                      descriptor: ctypes.c_void_p | None = None,
                      delete_access: bool = False, share: int = 3) -> int:
        try:
            length = len(name.encode("utf-16-le"))
        except UnicodeEncodeError as error:
            raise PrivateDirectoryError("BACKUP_STAGE_INVALID_NAME") from error
        if not length or length + 2 > 0xFFFF:
            raise PrivateDirectoryError("BACKUP_STAGE_INVALID_NAME")
        buffer = ctypes.create_unicode_buffer(name)
        native_name = _UnicodeString(length, length + 2, ctypes.cast(buffer, ctypes.c_void_p))
        attributes = _ObjectAttributes(ctypes.sizeof(_ObjectAttributes), parent, ctypes.pointer(native_name),
                                      0x40 | 0x1000, descriptor, None)
        handle, status = wintypes.HANDLE(), _IoStatus()
        access = 0x100000 | 0x20000 | 0x80 | 0x1 | (0x10000 if delete_access else 0)
        result = self.ntdll.NtCreateFile(ctypes.byref(handle), access, ctypes.byref(attributes),
            ctypes.byref(status), None, 0x10, share, 2 if create else 1,
            0x1 | 0x20 | 0x200000, None, 0)
        if result < 0 or result == 0x103:
            raise PrivateDirectoryError(f"BACKUP_STAGE_NATIVE_ERROR_{self.ntdll.RtlNtStatusToDosError(result)}")
        if handle.value is None:
            raise PrivateDirectoryError("BACKUP_STAGE_NATIVE_HANDLE_MISSING")
        return int(handle.value)

    def create_child(self, parent: int, name: str, user: str, *, delete_access: bool) -> int:
        sddl = "O:" + user + "D:P" + "".join(
            "(A;OICI;FA;;;" + sid + ")" for sid in sorted({user, "S-1-5-18"}))
        descriptor = ctypes.c_void_p()
        self.checked(self.advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(descriptor), None))
        try:
            self.information(parent)
            return self.open_relative(parent, name, create=True, descriptor=descriptor,
                                      delete_access=delete_access)
        finally:
            self.kernel.LocalFree(descriptor)

    def security(self, handle: int) -> str:
        owner, group, dacl, descriptor, text = (ctypes.c_void_p() for _ in range(5))
        error = self.advapi.GetSecurityInfo(handle, 1, 0x7, ctypes.byref(owner), ctypes.byref(group),
                                          ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if error:
            raise PrivateDirectoryError(f"BACKUP_STAGE_SECURITY_ERROR_{error}")
        try:
            self.checked(self.advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                descriptor, 1, 0x7, ctypes.byref(text), None))
            return ctypes.wstring_at(text)
        finally:
            if text:
                self.kernel.LocalFree(text)
            self.kernel.LocalFree(descriptor)

    def rename(self, source: int, parent: int, name: str) -> None:
        encoded = _name(name).encode("utf-16-le")
        offset = _RenameInformation.name.offset
        buffer = ctypes.create_string_buffer(max(ctypes.sizeof(_RenameInformation), offset + len(encoded) + 2))
        information = _RenameInformation.from_buffer(buffer)
        information.replace = 0
        information.root = parent
        information.name_length = len(encoded)
        ctypes.memmove(ctypes.addressof(buffer) + offset, encoded, len(encoded))
        status = _IoStatus()
        result = self.ntdll.NtSetInformationFile(source, ctypes.byref(status), buffer,
                                                offset + len(encoded), 10)
        if result < 0 or result == 0x103:
            raise PrivateDirectoryError(f"BACKUP_STAGE_RENAME_FAILED_{self.ntdll.RtlNtStatusToDosError(result)}")


@dataclass(slots=True)
class _HeldDirectory:
    handle: int | None
    path: Path
    parent: int | None
    identity: tuple[int, int]
    security: str
    private: bool


class PrivateBackupStage:
    """A context-scoped capability; successful publication is never rolled back."""

    def __init__(self, api: _StageNative, user: str, directories: list[_HeldDirectory],
                 handles: list[int]) -> None:
        self._api, self._user, self._directories = api, user, directories
        self._handles = handles
        self._active = True
        self._attempted = False
        self._published_path: Path | None = None

    @property
    def path(self) -> Path:
        return self._directories[-2].path

    @property
    def published_path(self) -> Path | None:
        return self._published_path

    def _check(self, directory: _HeldDirectory, handle: int) -> None:
        if self._api.information(handle) != directory.identity:
            raise PrivateDirectoryError("BACKUP_STAGE_IDENTITY_CHANGED")
        if self._api.security(handle) != directory.security:
            raise PrivateDirectoryError("BACKUP_STAGE_SECURITY_CHANGED")
        if directory.private:
            self._api.verify_security(handle, self._user)
        if self._api.information(handle) != directory.identity:
            raise PrivateDirectoryError("BACKUP_STAGE_IDENTITY_CHANGED")

    def require_held(self) -> None:
        if not self._active:
            raise PrivateDirectoryError("BACKUP_STAGE_CLOSED")
        for directory in self._directories:
            if directory.handle is None:
                raise PrivateDirectoryError("BACKUP_STAGE_PUBLICATION_INCOMPLETE")
            self._check(directory, directory.handle)
            observer = (self._api.open_root(directory.path, share=7) if directory.parent is None
                        else self._api.open_relative(directory.parent, directory.path.name, share=7))
            try:
                self._check(directory, observer)
            finally:
                self._api.close(observer)
            self._check(directory, directory.handle)

    def publish(self, final_name: str) -> Path:
        if not self._active:
            raise PrivateDirectoryError("BACKUP_STAGE_CLOSED")
        if self._attempted:
            raise PrivateDirectoryError("BACKUP_STAGE_PUBLICATION_ATTEMPTED")
        final_name = _name(final_name)
        stage, child = self._directories[-2:]
        if final_name.casefold() == stage.path.name.casefold():
            raise PrivateDirectoryError("BACKUP_STAGE_INVALID_NAME")
        self._attempted = True
        self.require_held()
        assert stage.parent is not None
        assert stage.handle is not None and child.handle is not None
        destination = stage.path.parent / final_name
        # Windows refuses a directory rename with any open descendant, even a
        # share-delete observer. Release only this guard after its final check;
        # the original stage DELETE handle and parent remain held throughout.
        self._api.close(child.handle)
        self._handles.remove(child.handle)
        child.handle = None
        self._api.rename(stage.handle, stage.parent, final_name)
        # Record success before any fallible post-publication observation.
        self._published_path = destination
        stage.path = destination
        child.path = destination / "artifacts"
        child.handle = self._api.open_relative(stage.handle, "artifacts")
        self._handles.append(child.handle)
        self.require_held()
        return destination


@contextmanager
def private_backup_stage(parent: Path, *, stage_name: str) -> Iterator[PrivateBackupStage]:
    """Create one absent private stage and retain its original native objects.

    The caller supplies a trusted application-owned parent. Existing parent
    permissions are observed and checked, never changed. All callers must close
    their own file handles before publishing. No failure recursively deletes data.
    """
    parent, stage_name = _path(parent), _name(stage_name)
    stage_path = _path(parent / stage_name)
    api = _StageNative()
    user = api.current_user()
    handles: list[int] = []
    directories: list[_HeldDirectory] = []
    capability: PrivateBackupStage | None = None
    body_error: BaseException | None = None

    def retain(handle: int, path: Path, parent_handle: int | None, *, private: bool = False) -> None:
        handles.append(handle)
        identity = api.information(handle)
        security = api.security(handle)
        if private:
            api.verify_security(handle, user)
        if api.information(handle) != identity:
            raise PrivateDirectoryError("BACKUP_STAGE_IDENTITY_CHANGED")
        directories.append(_HeldDirectory(handle, path, parent_handle, identity, security, private))

    try:
        for path in (*reversed(parent.parents), parent):
            prior = handles[-1] if handles else None
            handle = api.open_root(path) if prior is None else api.open_relative(prior, path.name)
            retain(handle, path, prior)
        parent_handle = handles[-1]
        retain(api.create_child(parent_handle, stage_name, user, delete_access=True),
               stage_path, parent_handle, private=True)
        stage_handle = handles[-1]
        retain(api.create_child(stage_handle, "artifacts", user, delete_access=False),
               stage_path / "artifacts", stage_handle, private=True)
        capability = PrivateBackupStage(api, user, directories, handles)
        capability.require_held()
        yield capability
    except BaseException as error:
        body_error = error
        raise
    finally:
        if capability is not None:
            capability._active = False
        errors: list[Exception] = []
        for handle in reversed(handles):
            try:
                api.close(handle)
            except Exception as error:
                errors.append(error)
        if errors:
            if body_error is not None:
                raise BaseExceptionGroup("Backup staging handle cleanup failed", [body_error, *errors]) from None
            raise ExceptionGroup("Backup staging handle cleanup failed", errors)
