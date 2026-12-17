"""Pure validation request shaping for controlled process execution."""

from typing import Any, Protocol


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
