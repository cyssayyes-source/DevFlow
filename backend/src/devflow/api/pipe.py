"""Bounded, exclusive I/O on the desktop child's inherited startup pipes."""

from __future__ import annotations

import os
import stat
import time
from typing import Any, BinaryIO

from devflow.api.transport.protocol import DesktopProtocolError, HandshakeDecoder, encode_handshake, handshake_codec


def _deadline(stream: BinaryIO, timeout: float) -> tuple[int, float]:
    if isinstance(timeout, bool) or not 0 < timeout <= 120:
        raise ValueError("Pipe deadline must be in (0, 120] seconds")
    descriptor = stream.fileno()
    if not stat.S_ISFIFO(os.fstat(descriptor).st_mode):
        raise DesktopProtocolError("HANDSHAKE_PIPE_REQUIRED")
    # Python 3.12 supports nonblocking pipe descriptors on both target platforms.
    os.set_blocking(descriptor, False)
    return descriptor, time.monotonic() + timeout


def _wait(deadline: float) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise DesktopProtocolError("HANDSHAKE_TIMEOUT")
    time.sleep(min(0.005, remaining))


def _close_owned(stream: BinaryIO) -> None:
    # CPython's standard streams use closefd=False: closing the wrapper alone
    # would keep the inherited OS handle open and prevent the parent seeing EOF.
    raw = getattr(stream, "raw", stream)
    descriptor = stream.fileno() if not getattr(raw, "closefd", True) else None
    try:
        stream.close()
    finally:
        if descriptor is not None:
            os.close(descriptor)


def read_startup_pipe(stream: BinaryIO, *, timeout: float = 10.0, protocol_version: int = 1) -> bytes:
    """Consume and close an owned pipe; require one valid frame followed by EOF.

    Call before the event loop starts, or from its bounded startup worker. The
    composition root supplies sys.stdin.buffer, never a client-selected handle.
    """
    decoder = HandshakeDecoder()
    document: bytes | None = None
    try:
        descriptor, deadline = _deadline(stream, timeout)
        while True:
            if time.monotonic() >= deadline:
                raise DesktopProtocolError("HANDSHAKE_TIMEOUT")
            try:
                chunk = os.read(descriptor, 4096)
            except BlockingIOError:
                _wait(deadline)
                continue
            if not chunk:
                decoder.finish()
                if document is None:
                    raise DesktopProtocolError("INCOMPLETE_HANDSHAKE")
                handshake_codec(protocol_version).desktop_from_json("StartupRequest", document)
                return document
            completed = decoder.feed(chunk)
            if completed is not None:
                document = completed
    except OSError:
        raise DesktopProtocolError("HANDSHAKE_PIPE_FAILED") from None
    finally:
        _close_owned(stream)


def write_listening_pipe(stream: BinaryIO, response: dict[str, Any], *, timeout: float = 10.0, protocol_version: int = 1) -> None:
    """Write the single signed response and close stdout while HTTP remains live."""
    try:
        frame = encode_handshake("Listening", response, protocol_version=protocol_version)
        descriptor, deadline = _deadline(stream, timeout)
        offset = 0
        while offset < len(frame):
            if time.monotonic() >= deadline:
                raise DesktopProtocolError("HANDSHAKE_TIMEOUT")
            try:
                written = os.write(descriptor, frame[offset:])
            except BlockingIOError:
                written = 0
            if written:
                offset += written
            else:
                _wait(deadline)
    except OSError:
        raise DesktopProtocolError("HANDSHAKE_PIPE_FAILED") from None
    finally:
        _close_owned(stream)
