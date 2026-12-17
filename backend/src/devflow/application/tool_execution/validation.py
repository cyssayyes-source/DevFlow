"""Pure validation request shaping for controlled process execution."""

from collections.abc import Sequence
from typing import Any, Protocol, TypeVar

from devflow.application.common.errors import AdmissionDenied


_Request = TypeVar("_Request")


class ValidationScope(Protocol):
    @property
    def executable(self) -> str: ...
    @property
    def start_directory(self) -> str: ...
    @property
    def top_level_directory(self) -> str: ...
    @property
    def pattern(self) -> str: ...
    @property
    def timeout_seconds(self) -> float | int: ...
    @property
    def max_output_bytes(self) -> int: ...


def selector_arguments(scope: ValidationScope) -> dict[str, Any]:
    """Build deterministic arguments for one frozen unittest scope."""
    return {"command": {"mode": "direct", "executable": scope.executable,
        "argv": ["-m", "unittest", "discover", "-s", scope.start_directory,
                 "-t", scope.top_level_directory, "-p", scope.pattern]},
        "cwd": ".", "timeout_seconds": scope.timeout_seconds, "max_output_bytes": scope.max_output_bytes}


def select_validation_request(scopes: Sequence[ValidationScope], requests: Sequence[_Request],
                              arguments: dict[str, Any]) -> _Request | None:
    """Resolve one exact selector against the frozen validation requests."""
    selected = [request for scope, request in zip(scopes, requests, strict=True)
                if arguments == selector_arguments(scope)]
    if len(selected) > 1:
        raise AdmissionDenied("VALIDATION_SELECTOR_AMBIGUOUS")
    return selected[0] if selected else None
