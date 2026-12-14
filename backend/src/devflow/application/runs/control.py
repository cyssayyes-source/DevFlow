"""Application port for durable Run pause and continue commands."""

from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True, slots=True)
class PauseCommand:
    run_id: str
    expected_pause_generation: int
    idempotency_key: str
    action: Literal["pause", "continue"]


@dataclass(frozen=True, slots=True)
class ControlReceipt:
    command_id: str
    run_id: str
    run_version: int
    pause_generation: int
    pause_status: Literal["active", "requested", "paused"]
    changed: bool


class RunControlPort(Protocol):
    """Acceptance means durable intent, not graph dispatch or a completed pause."""

    def set_pause(self, command: PauseCommand) -> ControlReceipt: ...


__all__ = ["ControlReceipt", "PauseCommand", "RunControlPort"]
