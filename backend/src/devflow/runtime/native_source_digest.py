"""Portable source identity for newly versioned trusted native catalogs."""

from hashlib import sha256


SOURCE_FORMAT = "utf8-crlf-to-lf-v1"


def source_digest(content: bytes) -> str:
    """Normalize checkout CRLF only; preserve all other source distinctions."""
    return sha256(content.decode("utf-8").replace("\r\n", "\n").encode("utf-8")).hexdigest()
