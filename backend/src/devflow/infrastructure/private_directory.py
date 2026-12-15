"""Private new Windows staging directories; no existing directory is modified."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any, Iterator

from devflow.application.common.errors import PrivateDirectoryError


@dataclass(frozen=True, slots=True)
class PrivateDirectoryIdentity:
    path: str
    volume_serial: int
    file_id: int
    owner_sid: str


class _UnicodeString(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("maximum", ctypes.c_ushort), ("buffer", ctypes.c_void_p)]


class _ObjectAttributes(ctypes.Structure):
    _fields_ = [("length", wintypes.ULONG), ("root", wintypes.HANDLE),
                ("name", ctypes.POINTER(_UnicodeString)), ("attributes", wintypes.ULONG),
                ("descriptor", ctypes.c_void_p), ("qos", ctypes.c_void_p)]


class _IoStatus(ctypes.Structure):
    _fields_ = [("status", ctypes.c_void_p), ("information", ctypes.c_size_t)]


class _FileInformation(ctypes.Structure):
    _fields_ = [("attributes", wintypes.DWORD), ("creation", wintypes.FILETIME),
                ("access", wintypes.FILETIME), ("write", wintypes.FILETIME),
                ("volume", wintypes.DWORD), ("size_high", wintypes.DWORD),
                ("size_low", wintypes.DWORD), ("links", wintypes.DWORD),
                ("index_high", wintypes.DWORD), ("index_low", wintypes.DWORD)]


class _AclSize(ctypes.Structure):
    _fields_ = [("count", wintypes.DWORD), ("used", wintypes.DWORD), ("free", wintypes.DWORD)]


class _AceHeader(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("size", ctypes.c_ushort)]


class _AllowedAce(ctypes.Structure):
    _fields_ = [("header", _AceHeader), ("mask", wintypes.DWORD), ("sid_start", wintypes.DWORD)]


class _SidAttributes(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p), ("attributes", wintypes.DWORD)]


_FULL = 0x1F01FF
_SYSTEM_SID = "S-1-5-18"


class _WindowsSecurity:
    def __init__(self) -> None:
        if os.name != "nt":
            raise PrivateDirectoryError("PRIVATE_DIRECTORY_UNSUPPORTED")
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self.ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
        signatures: tuple[tuple[Any, str, list[Any], Any], ...] = (
            (self.kernel, "GetCurrentProcess", [], wintypes.HANDLE),
            (self.kernel, "CloseHandle", [wintypes.HANDLE], wintypes.BOOL),
            (self.kernel, "LocalFree", [ctypes.c_void_p], ctypes.c_void_p),
            (self.kernel, "CreateFileW", [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE], wintypes.HANDLE),
            (self.kernel, "GetFileInformationByHandle", [wintypes.HANDLE, ctypes.POINTER(_FileInformation)], wintypes.BOOL),
            (self.advapi, "OpenProcessToken", [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)], wintypes.BOOL),
            (self.advapi, "GetTokenInformation", [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
            (self.advapi, "ConvertSidToStringSidW", [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)], wintypes.BOOL),
            (self.advapi, "ConvertStringSecurityDescriptorToSecurityDescriptorW", [wintypes.LPCWSTR, wintypes.DWORD,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
            (self.advapi, "GetSecurityInfo", [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
                ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)], wintypes.DWORD),
            (self.advapi, "GetSecurityDescriptorControl", [ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_ushort), ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
            (self.advapi, "IsValidSid", [ctypes.c_void_p], wintypes.BOOL),
            (self.advapi, "GetLengthSid", [ctypes.c_void_p], wintypes.DWORD),
            (self.advapi, "IsValidAcl", [ctypes.c_void_p], wintypes.BOOL),
            (self.advapi, "GetAclInformation", [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_int], wintypes.BOOL),
            (self.advapi, "GetAce", [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)], wintypes.BOOL),
            (self.ntdll, "NtCreateFile", [ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD,
                ctypes.POINTER(_ObjectAttributes), ctypes.POINTER(_IoStatus), ctypes.c_void_p,
                wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                wintypes.DWORD], wintypes.LONG),
            (self.ntdll, "RtlNtStatusToDosError", [wintypes.LONG], wintypes.ULONG),
        )
        for library, name, arguments, result in signatures:
            function = getattr(library, name)
            function.argtypes, function.restype = arguments, result

    @staticmethod
    def checked(result: Any) -> None:
        if not result:
            raise PrivateDirectoryError(f"PRIVATE_DIRECTORY_OS_ERROR_{ctypes.get_last_error()}")

    def close(self, handle: int) -> None:
        self.checked(self.kernel.CloseHandle(handle))

    def sid_text(self, pointer: ctypes.c_void_p) -> str:
        if not pointer or not self.advapi.IsValidSid(pointer):
            raise PrivateDirectoryError("PRIVATE_DIRECTORY_INVALID_SID")
        value = ctypes.c_void_p()
        self.checked(self.advapi.ConvertSidToStringSidW(pointer, ctypes.byref(value)))
        try:
            return ctypes.wstring_at(value)
        finally:
            self.kernel.LocalFree(value)

    def current_user(self) -> str:
        token = wintypes.HANDLE()
        self.checked(self.advapi.OpenProcessToken(self.kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)))
        try:
            size = wintypes.DWORD()
            self.advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
            if ctypes.get_last_error() != 122 or not 0 < size.value <= 65536:
                raise PrivateDirectoryError("PRIVATE_DIRECTORY_TOKEN_UNAVAILABLE")
            buffer = ctypes.create_string_buffer(size.value)
            self.checked(self.advapi.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)))
            return self.sid_text(ctypes.c_void_p(_SidAttributes.from_buffer(buffer).sid))
        finally:
            assert token.value is not None
            self.close(token.value)

    def open_directory(self, path: Path, *, security: bool) -> int:
        # Sharing limits replacement, but attribute writes still require native
        # handle-relative traversal and explicit reparse checks below.
        handle = self.kernel.CreateFileW(str(path), 0x1 | 0x80 | (0x20000 if security else 0), 0x1,
                                        None, 3, 0x02000000 | 0x00200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise PrivateDirectoryError(f"PRIVATE_DIRECTORY_OPEN_FAILED_{ctypes.get_last_error()}")
        return int(handle)

    def relative_directory(self, parent: int, name: str, *, create: bool = False,
                           descriptor: ctypes.c_void_p | None = None) -> int:
        try:
            length = len(name.encode("utf-16-le"))
        except UnicodeEncodeError as error:
            raise PrivateDirectoryError("PRIVATE_DIRECTORY_UNSAFE_PATH") from error
        if not length or length + 2 > 0xFFFF:
            raise PrivateDirectoryError("PRIVATE_DIRECTORY_UNSAFE_PATH")
        buffer = ctypes.create_unicode_buffer(name)
        native_name = _UnicodeString(length, length + 2, ctypes.cast(buffer, ctypes.c_void_p))
        attributes = _ObjectAttributes(ctypes.sizeof(_ObjectAttributes), parent, ctypes.pointer(native_name),
                                      0x40 | 0x1000, descriptor, None)
        handle, status = wintypes.HANDLE(), _IoStatus()
        result = self.ntdll.NtCreateFile(ctypes.byref(handle), 0x100000 | 0x20000 | 0x80 | 0x1,
            ctypes.byref(attributes), ctypes.byref(status), None, 0x10, 0x1, 2 if create else 1,
            0x1 | 0x20 | 0x200000, None, 0)
        if result < 0:
            raise PrivateDirectoryError(f"PRIVATE_DIRECTORY_NATIVE_ERROR_{self.ntdll.RtlNtStatusToDosError(result)}")
        if handle.value is None:
            raise PrivateDirectoryError("PRIVATE_DIRECTORY_NATIVE_HANDLE_MISSING")
        return int(handle.value)

    def information(self, handle: int) -> tuple[int, int]:
        value = _FileInformation()
        self.checked(self.kernel.GetFileInformationByHandle(handle, ctypes.byref(value)))
        if not value.attributes & 0x10 or value.attributes & 0x400:
            raise PrivateDirectoryError("PRIVATE_DIRECTORY_UNSAFE_PATH")
        return int(value.volume), int(value.index_high) << 32 | int(value.index_low)

    def verify_security(self, handle: int, user: str) -> None:
        owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        error = self.advapi.GetSecurityInfo(handle, 1, 0x1 | 0x4, ctypes.byref(owner), None,
                                          ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if error:
            raise PrivateDirectoryError(f"PRIVATE_DIRECTORY_SECURITY_ERROR_{error}")
        try:
            control, revision = ctypes.c_ushort(), wintypes.DWORD()
            self.checked(self.advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)))
            if (not control.value & 0x1000 or not control.value & 0x4 or not dacl
                    or self.sid_text(owner) != user or not self.advapi.IsValidAcl(dacl)):
                raise PrivateDirectoryError("PRIVATE_DIRECTORY_DACL_REJECTED")
            size = _AclSize()
            self.checked(self.advapi.GetAclInformation(dacl, ctypes.byref(size), ctypes.sizeof(size), 2))
            expected = {user, _SYSTEM_SID}
            if size.count != len(expected):
                raise PrivateDirectoryError("PRIVATE_DIRECTORY_DACL_REJECTED")
            observed: set[str] = set()
            for index in range(size.count):
                pointer = ctypes.c_void_p()
                self.checked(self.advapi.GetAce(dacl, index, ctypes.byref(pointer)))
                address = pointer.value
                if address is None:
                    raise PrivateDirectoryError("PRIVATE_DIRECTORY_DACL_REJECTED")
                ace = _AllowedAce.from_address(address)
                if ace.header.kind != 0 or ace.header.flags != 0x3 or ace.mask != _FULL or ace.header.size < 16:
                    raise PrivateDirectoryError("PRIVATE_DIRECTORY_DACL_REJECTED")
                sid = ctypes.c_void_p(address + _AllowedAce.sid_start.offset)
                value = self.sid_text(sid)
                if self.advapi.GetLengthSid(sid) + _AllowedAce.sid_start.offset != ace.header.size or value in observed:
                    raise PrivateDirectoryError("PRIVATE_DIRECTORY_DACL_REJECTED")
                observed.add(value)
            if observed != expected:
                raise PrivateDirectoryError("PRIVATE_DIRECTORY_DACL_REJECTED")
        finally:
            self.kernel.LocalFree(descriptor)

    def create(self, path: Path, user: str, parent: int) -> int:
        sddl = "O:" + user + "D:P" + "".join("(A;OICI;FA;;;" + sid + ")" for sid in sorted({user, _SYSTEM_SID}))
        descriptor = ctypes.c_void_p()
        self.checked(self.advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None))
        try:
            self.information(parent)
            return self.relative_directory(parent, path.name, create=True, descriptor=descriptor)
        finally:
            self.kernel.LocalFree(descriptor)


def _path(value: Path) -> Path:
    if not isinstance(value, Path):
        raise TypeError("An absolute local Path is required")
    if os.name != "nt":
        raise PrivateDirectoryError("PRIVATE_DIRECTORY_UNSUPPORTED")
    try:
        encoded_length = len(str(value).encode("utf-16-le"))
    except UnicodeEncodeError as error:
        raise PrivateDirectoryError("PRIVATE_DIRECTORY_UNSAFE_PATH") from error
    if (not value.is_absolute() or encoded_length > 32760 * 2 or len(value.parts) > 256
            or len(value.drive) != 2 or value.drive[1] != ":"
            or not value.name or any(part in {".", ".."} or part.endswith((" ", ".")) or any(c in part for c in ':\0<>|?*')
                                     for part in value.parts[1:])):
        raise PrivateDirectoryError("PRIVATE_DIRECTORY_UNSAFE_PATH")
    return value


@contextmanager
def _ancestors(api: _WindowsSecurity, path: Path) -> Iterator[int]:
    handles: list[int] = []
    try:
        for parent in reversed(path.parents):
            handle = (api.open_directory(parent, security=False) if not handles
                      else api.relative_directory(handles[-1], parent.name))
            handles.append(handle)
            api.information(handle)
        yield handles[-1]
        for handle in handles:
            api.information(handle)
    finally:
        errors = []
        for handle in reversed(handles):
            try:
                api.close(handle)
            except PrivateDirectoryError as error:
                errors.append(error)
        if errors:
            raise ExceptionGroup("Private directory parent handle cleanup failed", errors)


def _verify(api: _WindowsSecurity, handle: int, path: Path, user: str,
            expected: PrivateDirectoryIdentity | None) -> PrivateDirectoryIdentity:
    try:
        volume, identity = api.information(handle)
        api.verify_security(handle, user)
        if api.information(handle) != (volume, identity):
            raise PrivateDirectoryError("PRIVATE_DIRECTORY_IDENTITY_CHANGED")
        result = PrivateDirectoryIdentity(str(path), volume, identity, user)
        if expected is not None and result != expected:
            raise PrivateDirectoryError("PRIVATE_DIRECTORY_IDENTITY_CHANGED")
        return result
    finally:
        api.close(handle)


def create_private_directory(path: Path) -> PrivateDirectoryIdentity:
    """Create one absent directory with a protected DACL in the creation call.

    A post-creation verification failure leaves the directory in place for an
    operator to inspect; no existing path is deleted or has its ACL changed.
    """
    path = _path(path)
    api = _WindowsSecurity()
    user = api.current_user()
    with _ancestors(api, path) as parent:
        handle = api.create(path, user, parent)
        return _verify(api, handle, path, user, None)


def verify_private_directory(path: Path, *, expected_identity: PrivateDirectoryIdentity | None = None) -> PrivateDirectoryIdentity:
    """Observe exact identity and private permissions; does not hold a lease."""
    path = _path(path)
    if expected_identity is not None and not isinstance(expected_identity, PrivateDirectoryIdentity):
        raise TypeError("Expected private directory identity is invalid")
    api = _WindowsSecurity()
    user = api.current_user()
    with _ancestors(api, path) as parent:
        handle = api.relative_directory(parent, path.name)
        return _verify(api, handle, path, user, expected_identity)
