"""Run creation intent values and immutable admission rules."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from contracts.validation import loads, validate
from devflow.application.common.errors import AdmissionDenied


@dataclass(frozen=True, slots=True)
class RunCreationIntent:
    id: str
    sha256: str
    content: bytes

    def document(self) -> dict[str, Any]:
        return cast(dict[str, Any], loads(self.content))


@dataclass(frozen=True, slots=True)
class CreationResolution:
    status: Literal["prepared", "consumed", "revoked"]
    run: dict[str, Any] | None


def validate_intent_identifier(value: str) -> None:
    validate("common.schema.json", value, "Id", version=2)


def validate_intent_reference(intent_id: str, digest: str, confirmation_scope: str) -> None:
    """Validate a caller's exact reference before any intent lookup."""
    validate_intent_identifier(intent_id)
    validate_intent_identifier(confirmation_scope)
    if (type(digest) is not str or len(digest) != 64
            or any(character not in "0123456789abcdef" for character in digest)):
        raise AdmissionDenied("RUN_CREATION_INTENT_DIGEST_REQUIRED")


def validate_intent_lifetime(ttl_seconds: int) -> None:
    if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 300:
        raise ValueError("Intent lifetime must be an integer in [1, 300]")


def require_intent_unused(status: str, created_at: str, expires_at: str, now: datetime) -> None:
    """Require a prepared intent to be within its half-open validity interval."""
    if status != "prepared":
        raise AdmissionDenied("RUN_CREATION_INTENT_REVOKED")
    if not datetime.fromisoformat(created_at) <= now < datetime.fromisoformat(expires_at):
        raise AdmissionDenied("RUN_CREATION_INTENT_EXPIRED")
