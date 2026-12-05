"""Native handler facts before runtime-owned artifact publication and journaling."""

from dataclasses import dataclass
from typing import Any, Callable, Literal, Protocol


@dataclass(frozen=True)
class NativeObservation:
    data: dict[str, Any]
    evidence: dict[str, Any]
    truncated: bool = False


class FileAccessGuard(Protocol):
    def __call__(self, path: str, operation: Literal["list", "read"]) -> bool:
        """Check the exact invocation's authorized path scope before observation."""
        ...


Checkpoint = Callable[[], None]
