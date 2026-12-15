"""Bind a prepared document to one gateway lifetime."""

from dataclasses import dataclass, field
import hmac
import secrets
from typing import Any, cast

from contracts.validation import loads
from devflow.application.common.errors import AdmissionDenied


@dataclass(frozen=True, slots=True)
class PreparedToolCall:
    document: bytes
    proof: bytes = field(repr=False)


class ToolPreflight:
    def __init__(self) -> None:
        self._key = secrets.token_bytes(32)

    def seal(self, document: bytes) -> PreparedToolCall:
        return PreparedToolCall(document, hmac.digest(self._key, document, "sha256"))

    def open(self, prepared: PreparedToolCall) -> dict[str, Any]:
        if not isinstance(prepared, PreparedToolCall) or not hmac.compare_digest(
            hmac.digest(self._key, prepared.document, "sha256"), prepared.proof
        ):
            raise AdmissionDenied("TOOL_PREFLIGHT_REQUIRED")
        return cast(dict[str, Any], loads(prepared.document))
