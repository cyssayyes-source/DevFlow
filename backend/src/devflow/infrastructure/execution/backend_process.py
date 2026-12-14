"""Read-only Windows backend-root inspection with retained, verified handles."""

import ctypes
from ctypes import wintypes as w
import hashlib
import os
import threading
from types import TracebackType
from typing import Self
from uuid import UUID

from devflow.application.tool_execution.backend_process import (
    BackendProcessError, BackendProcessIdentity, BackendProcessObservation,
    BackendProcessUnknownReason,
)


def _local_scope() -> str:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                            0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            value, kind = winreg.QueryValueEx(key, "MachineGuid")
        if kind != winreg.REG_SZ or not isinstance(value, str):
            raise ValueError("Invalid Windows machine identity")
        identifier = UUID(value)
        if identifier.int == 0:
            raise ValueError("Empty Windows machine identity")
    except (OSError, ValueError) as exc:
        raise BackendProcessError("BACKEND_PROCESS_SCOPE_UNAVAILABLE") from exc
    return "windows-machine-v1:" + hashlib.sha256(identifier.bytes).hexdigest()


class _ProcessApi:
    def __init__(self) -> None:
        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        declarations = {
            "OpenProcess": ([w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
            "GetProcessId": ([w.HANDLE], w.DWORD),
            "GetProcessTimes": ([w.HANDLE, ctypes.POINTER(w.FILETIME), ctypes.POINTER(w.FILETIME),
                                 ctypes.POINTER(w.FILETIME), ctypes.POINTER(w.FILETIME)], w.BOOL),
            "WaitForSingleObject": ([w.HANDLE, w.DWORD], w.DWORD),
            "CloseHandle": ([w.HANDLE], w.BOOL),
        }
        for name, (arguments, result) in declarations.items():
            function = getattr(self._kernel, name)
            function.argtypes, function.restype = arguments, result

    def open(self, pid: int) -> int:
        # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION; never inheritable.
        handle = self._kernel.OpenProcess(0x100000 | 0x1000, False, pid)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        return int(handle)

    def pid(self, handle: int) -> int:
        result = int(self._kernel.GetProcessId(handle))
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    def creation_time(self, handle: int) -> int:
        times = [w.FILETIME() for _ in range(4)]
        if not self._kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times)):
            raise ctypes.WinError(ctypes.get_last_error())
        return int((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)

    def wait(self, handle: int) -> int:
        return int(self._kernel.WaitForSingleObject(handle, 0))

    def close(self, handle: int) -> None:
        if not self._kernel.CloseHandle(handle):
            raise ctypes.WinError(ctypes.get_last_error())


class WindowsBackendProcessProbe:
    """Scope is the local Windows installation, not a portable machine attestation.

    Trusted runtime construction and persisted owner registration are required.
    An OS clone retaining MachineGuid must not share this recovery trust domain.
    Verified handles are retained until close(), including exited processes. A
    fresh probe reports exact absence/reuse separately from a signaled original
    handle. These deductions require a previously captured, trusted identity.
    """

    def __init__(self, *, max_handles: int = 256) -> None:
        if os.name != "nt":
            raise BackendProcessError("BACKEND_PROCESS_CAPABILITY_UNAVAILABLE")
        if type(max_handles) is not int or not 1 <= max_handles <= 4096:
            raise ValueError("Backend process handle limit must be between 1 and 4096")
        self._scope = _local_scope()
        self._api = _ProcessApi()
        self._max_handles = max_handles
        self._handles: dict[BackendProcessIdentity, int] = {}
        self._pending_close: set[int] = set()
        self._current: BackendProcessIdentity | None = None
        self._lock = threading.RLock()
        self._closed = False

    def capture_current(self) -> BackendProcessIdentity:
        with self._lock:
            if self._closed:
                raise BackendProcessError("BACKEND_PROCESS_PROBE_CLOSED")
            if self._current is not None:
                return self._current
            if len(self._handles) + len(self._pending_close) >= self._max_handles:
                raise BackendProcessError("BACKEND_PROCESS_RESOURCE_LIMIT")
            handle = None
            try:
                pid = os.getpid()
                handle = self._api.open(pid)
                identity = BackendProcessIdentity(self._scope, pid, self._api.creation_time(handle))
                if self._observe(identity, handle).state != "alive":
                    raise BackendProcessError("BACKEND_PROCESS_CAPTURE_FAILED")
                if identity not in self._handles:
                    self._handles[identity] = handle
                    handle = None
                self._current = identity
                return identity
            except OSError as exc:
                raise BackendProcessError("BACKEND_PROCESS_CAPTURE_FAILED") from exc
            finally:
                if handle is not None:
                    if not self._release(handle):
                        raise BackendProcessError("BACKEND_PROCESS_HANDLE_CLOSE_FAILED")

    def _release(self, handle: int) -> bool:
        try:
            self._api.close(handle)
        except OSError:
            self._pending_close.add(handle)
            return False
        self._pending_close.discard(handle)
        return True

    def _observe(self, identity: BackendProcessIdentity, handle: int,
                 *, newly_opened: bool = False) -> BackendProcessObservation:
        try:
            if self._api.pid(handle) != identity.pid:
                return BackendProcessObservation(identity, "unknown", "identity_mismatch")
            created = self._api.creation_time(handle)
            if not 0 < created < 2**64:
                return BackendProcessObservation(identity, "unknown", "inspection_failed")
            if created != identity.creation_time_100ns:
                if newly_opened:
                    return BackendProcessObservation(identity, "exited", "pid_reused")
                return BackendProcessObservation(identity, "unknown", "identity_mismatch")
            state = self._api.wait(handle)
            if state == 0:
                return BackendProcessObservation(identity, "exited", "handle_signaled")
            if state == 0x102:
                return BackendProcessObservation(identity, "alive")
        except OSError:
            pass
        return BackendProcessObservation(identity, "unknown", "inspection_failed")

    def inspect(self, identity: BackendProcessIdentity) -> BackendProcessObservation:
        if not isinstance(identity, BackendProcessIdentity):
            raise ValueError("A registered backend process identity is required")
        with self._lock:
            if self._closed:
                return BackendProcessObservation(identity, "unknown", "probe_closed")
            if identity.local_scope != self._scope:
                return BackendProcessObservation(identity, "unknown", "scope_mismatch")
            if identity in self._handles:
                return self._observe(identity, self._handles[identity])
            if len(self._handles) + len(self._pending_close) >= self._max_handles:
                return BackendProcessObservation(identity, "unknown", "resource_limit")
            try:
                handle = self._api.open(identity.pid)
            except OSError as exc:
                # Fixed valid access flags and a captured nonzero DWORD PID:
                # ERROR_INVALID_PARAMETER means the old PID no longer exists.
                code = getattr(exc, "winerror", None)
                if code == 87:
                    return BackendProcessObservation(identity, "exited", "pid_not_found")
                reason: BackendProcessUnknownReason = "inspection_failed"
                if code == 5:
                    reason = "access_denied"
                elif code == 1168:
                    reason = "process_unavailable"
                return BackendProcessObservation(identity, "unknown", reason)
            observation = self._observe(identity, handle, newly_opened=True)
            if observation.state == "unknown" or observation.reason == "pid_reused":
                if not self._release(handle):
                    return BackendProcessObservation(identity, "unknown", "inspection_failed")
            else:
                self._handles[identity] = handle
            return observation

    def close(self) -> None:
        with self._lock:
            self._closed = True
            failed = False
            for identity, handle in tuple(self._handles.items()):
                try:
                    self._api.close(handle)
                except OSError:
                    failed = True
                else:
                    del self._handles[identity]
            for handle in tuple(self._pending_close):
                if not self._release(handle):
                    failed = True
            if failed:
                raise BackendProcessError("BACKEND_PROCESS_HANDLE_CLOSE_FAILED")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 traceback: TracebackType | None) -> None:
        self.close()
