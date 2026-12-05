"""Ownership of the fixed inherited desktop liveness pipe, without reader threads."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import os
import sys


class OwnerPipeError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _verify_windows_pipe(descriptor: int) -> None:
    if sys.platform != "win32":
        raise OwnerPipeError("OWNER_PIPE_WINDOWS_REQUIRED")
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetFileType.argtypes = [wintypes.HANDLE]
    kernel.GetFileType.restype = wintypes.DWORD
    compare = ctypes.WinDLL("kernelbase", use_last_error=True).CompareObjectHandles
    compare.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    compare.restype = wintypes.BOOL
    handle = msvcrt.get_osfhandle(descriptor)
    if kernel.GetFileType(handle) != 3:
        raise OwnerPipeError("OWNER_PIPE_REQUIRED")
    for standard in (0, 1, 2):
        try:
            other = msvcrt.get_osfhandle(standard)
        except OSError:
            continue
        if handle == other or compare(handle, other):
            raise OwnerPipeError("OWNER_PIPE_STANDARD_ALIAS")


class OwnerWatch:
    """Adopt once before startup I/O; a single event-loop task owns observation."""

    def __init__(self, descriptor: int) -> None:
        if type(descriptor) is not int or descriptor != 3:
            raise OwnerPipeError("OWNER_PIPE_DESCRIPTOR_REQUIRED")
        self._descriptor: int | None = None
        self._loss: str | None = None
        self._watching = False
        try:
            _verify_windows_pipe(descriptor)
            self._descriptor = descriptor
            os.set_inheritable(descriptor, False)
            os.set_blocking(descriptor, False)
            self.require_alive()
        except OSError:
            self.close()
            raise OwnerPipeError("OWNER_PIPE_UNAVAILABLE") from None
        except Exception:
            self.close()
            raise

    def require_alive(self) -> None:
        if self._descriptor is None:
            raise OwnerPipeError("OWNER_PIPE_CLOSED")
        if self._loss is None:
            try:
                data = os.read(self._descriptor, 1)
            except BlockingIOError:
                return
            except OSError:
                self._loss = "OWNER_PIPE_FAILED"
            else:
                self._loss = "OWNER_PIPE_PAYLOAD_FORBIDDEN" if data else "OWNER_PIPE_EOF"
        raise OwnerPipeError(self._loss)

    async def wait_lost(self, on_loss: Callable[[], None]) -> str:
        if self._watching:
            raise OwnerPipeError("OWNER_PIPE_ALREADY_WATCHED")
        self._watching = True
        try:
            while True:
                try:
                    self.require_alive()
                except OwnerPipeError as error:
                    on_loss()
                    return error.code
                await asyncio.sleep(0.025)
        finally:
            self._watching = False

    def close(self) -> None:
        descriptor, self._descriptor = self._descriptor, None
        if descriptor is not None:
            os.close(descriptor)
