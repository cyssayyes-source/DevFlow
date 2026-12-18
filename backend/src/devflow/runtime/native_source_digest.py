"""Portable source identity for newly versioned trusted native catalogs."""

from hashlib import sha256


# Keep the gateway's application policies and transaction adapters in every native fingerprint.
GATEWAY_SOURCES = (
    "runtime/tools.py",
    "application/tool_execution/admission.py",
    "application/tool_execution/planning.py",
    "application/tool_execution/reserve.py",
    "application/tool_execution/settle.py",
    "infrastructure/sqlite/repositories/tools.py",
    "application/runs/limits.py",
    "infrastructure/sqlite/repositories/accounting.py",
)

SOURCE_FORMAT = "utf8-crlf-to-lf-v1"


def source_digest(content: bytes) -> str:
    """Normalize checkout CRLF only; preserve all other source distinctions."""
    return sha256(content.decode("utf-8").replace("\r\n", "\n").encode("utf-8")).hexdigest()
