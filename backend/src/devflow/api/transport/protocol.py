"""Canonical desktop startup handshake protocol capabilities."""

from devflow.api.desktop import (
    DesktopProtocolError, HandshakeDecoder, encode_handshake, handshake_codec,
)

__all__ = ["DesktopProtocolError", "HandshakeDecoder", "encode_handshake", "handshake_codec"]