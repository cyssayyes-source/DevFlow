"""Validation shared by explicit memory commands and candidate review."""

from datetime import datetime, timezone
from hashlib import sha256
import re


KINDS = frozenset(("user_preference", "project_convention", "task_experience"))
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
TERM = re.compile(r"[^\W_]+")
_SENSITIVE = re.compile(
    r"-----BEGIN [^\r\n]{0,40}PRIVATE KEY-----"
    r"|\b(?:sk-[\w-]{16,}|github_pat_[\w-]{16,}|gh[pousr]_[\w-]{16,}|xox[baprs]-[\w-]{12,}|AKIA[A-Z0-9]{16})\b"
    r"|\b(?:api[_ -]?key|access[_ -]?token|auth[_ -]?token|password|passwd|secret|(?:set-)?cookie)"
    r"""["']?\s*[:=]\s*\S+"""
    r"|\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"
    r"|://[^/\s:@]+:[^/\s@]+@"
    r"|\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b"
    r"|\b\d{3}-\d{2}-\d{4}\b",
    re.IGNORECASE,
)


class MemoryOperationError(RuntimeError):
    """Base error for explicit memory operations."""


class MemoryConflict(MemoryOperationError):
    """The expected memory revision has changed."""


class MemoryIntentRequired(MemoryOperationError):
    """A mutation requires a deliberate user action."""


class MemoryNotFound(MemoryOperationError):
    """The record is unavailable in the authorized scope."""


class MemoryScopeError(MemoryOperationError):
    """The scope is invalid or unavailable to the caller."""


class SensitiveMemoryError(MemoryOperationError):
    """The requested text resembles sensitive data."""


def identifier(value: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError("Expected a bounded opaque identifier")
    return value


def require_intent(user_intent: bool) -> None:
    if user_intent is not True:
        raise MemoryIntentRequired("Memory changes require explicit user intent")


def revision(value: int) -> int:
    if type(value) is not int or not 1 <= value <= 9007199254740991:
        raise ValueError("Expected a positive memory revision")
    return value


def limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= 100:
        raise ValueError("Expected a memory limit from 1 to 100")
    return value


def timestamp(value: datetime) -> str:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Memory timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def validate_text(value: str, minimum: int, maximum: int) -> None:
    if not isinstance(value, str) or not minimum <= len(value) <= maximum or (minimum and not value.strip()):
        raise ValueError("Memory text is empty or exceeds its length limit")
    if any((ord(char) < 32 and char not in "\r\n\t") or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError("Memory text contains unsupported characters")
    if _SENSITIVE.search(value):
        raise SensitiveMemoryError("Text resembles sensitive data and cannot be saved")


def receipt_key(key: str) -> str:
    return sha256(identifier(key).encode("ascii")).hexdigest()


def search_terms(query: str) -> str | None:
    if not isinstance(query, str) or len(query) > 512:
        raise ValueError("Memory query exceeds its length limit")
    terms = list(dict.fromkeys(TERM.findall(query)))
    if any(len(term) > 64 for term in terms) or len(terms) > 16:
        raise ValueError("Memory query contains too many or oversized terms")
    return " AND ".join(f'"{term}"*' for term in terms) if terms else None
