"""Internal backend-root identity facts, not tool-tree or writer retirement proof."""

from dataclasses import dataclass
from typing import Literal, Protocol


BackendProcessState = Literal["alive", "exited", "unknown"]
BackendProcessUnknownReason = Literal[
    "scope_mismatch", "identity_mismatch", "process_unavailable", "access_denied",
    "inspection_failed", "probe_closed", "resource_limit",
]
BackendProcessExitReason = Literal["handle_signaled", "pid_not_found", "pid_reused"]


@dataclass(frozen=True, slots=True)
class BackendProcessIdentity:
    local_scope: str
    pid: int
    creation_time_100ns: int

    def __post_init__(self) -> None:
        if (not isinstance(self.local_scope, str) or not self.local_scope
                or len(self.local_scope) > 256 or not self.local_scope.isascii()
                or any(not 33 <= ord(character) <= 126 for character in self.local_scope)):
            raise ValueError("Invalid backend process scope")
        if type(self.pid) is not int or not 0 < self.pid < 2**32:
            raise ValueError("Invalid backend process PID")
        if type(self.creation_time_100ns) is not int or not 0 < self.creation_time_100ns < 2**64:
            raise ValueError("Invalid backend process creation FILETIME")


@dataclass(frozen=True, slots=True)
class BackendProcessObservation:
    identity: BackendProcessIdentity
    state: BackendProcessState
    reason: BackendProcessUnknownReason | BackendProcessExitReason | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.identity, BackendProcessIdentity):
            raise ValueError("A backend process identity is required")
        if self.state not in {"alive", "exited", "unknown"}:
            raise ValueError("Invalid backend process state")
        if self.state == "unknown":
            if self.reason not in {
                "scope_mismatch", "identity_mismatch", "process_unavailable", "access_denied",
                "inspection_failed", "probe_closed", "resource_limit",
            }:
                raise ValueError("Unknown backend process facts require a reason")
        elif self.state == "exited":
            if self.reason not in {"handle_signaled", "pid_not_found", "pid_reused"}:
                raise ValueError("Exited backend process facts require their evidence basis")
        elif self.reason is not None:
            raise ValueError("Alive backend process facts cannot have an exit or unknown reason")


class BackendProcessError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class BackendProcessProbe(Protocol):
    """A trusted runtime registers capture_current() against its worker identity.

    inspect() accepts only those registered identities, never renderer-selected
    PIDs. Results describe the root at observation time; they grant no admission
    and do not establish child, tool, remote request or checkpoint-writer state.
    """

    def capture_current(self) -> BackendProcessIdentity: ...

    def inspect(self, identity: BackendProcessIdentity) -> BackendProcessObservation: ...

    def close(self) -> None:
        """Release observation resources without stopping any process."""
        ...
