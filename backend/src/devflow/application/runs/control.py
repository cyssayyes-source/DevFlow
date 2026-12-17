"""Application port for durable Run pause and continue commands."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from contracts.validation import validate
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.runs.admission import PauseStatus
from devflow.application.runs.cancel import TERMINAL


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
    pause_status: PauseStatus
    changed: bool


class RunControlPort(Protocol):
    """Acceptance means durable intent, not graph dispatch or a completed pause."""

    def set_pause(self, command: PauseCommand) -> ControlReceipt: ...


@dataclass(frozen=True, slots=True)
class PauseFacts:
    status: str
    version: int
    pause_status: PauseStatus
    pause_generation: int
    cancel_requested_at: str | None
    stop_reason: str | None


class PauseLedger(Protocol):
    def original(self, command: PauseCommand) -> ControlReceipt | None: ...
    def facts(self, run_id: str) -> PauseFacts | None: ...
    def has_claim(self, run_id: str) -> bool: ...
    def transition(self, run_id: str, status: PauseStatus, generation: int, now: str) -> None: ...
    def store(self, command: PauseCommand, receipt: ControlReceipt, now: str) -> None: ...


def stage_pause(ledger: PauseLedger, command: PauseCommand, timestamp: Callable[[], str]) -> ControlReceipt:
    """Replay the original command before checking the current pause generation."""
    validate("common.schema.json", command.run_id, "Id", version=2)
    validate(
        "api.schema.json", {"expected_pause_generation": command.expected_pause_generation}, "PauseRequest", version=2
    )
    if command.action not in ("pause", "continue"):
        raise ValueError("Unsupported pause action")
    previous = ledger.original(command)
    if previous is not None:
        return previous
    run = ledger.facts(command.run_id)
    if run is None or run.status in TERMINAL:
        raise AdmissionDenied("RUN_TERMINAL_OR_MISSING")
    if run.status == "cancelling" or run.cancel_requested_at is not None or run.stop_reason is not None:
        raise AdmissionDenied("RUN_STOPPING")
    if run.pause_generation != command.expected_pause_generation:
        raise AdmissionDenied("PAUSE_GENERATION_CONFLICT")
    changed = (run.pause_status == "active") == (command.action == "pause")
    now = timestamp()
    generation = run.pause_generation + int(changed)
    status = run.pause_status
    if changed:
        status = "active" if command.action == "continue" else "requested"
        if command.action == "pause" and run.status == "queued":
            if ledger.has_claim(command.run_id):
                raise StorageError("Queued Run unexpectedly holds a claim")
            status = "paused"
        ledger.transition(command.run_id, status, generation, now)
    receipt = ControlReceipt(
        command.idempotency_key, command.run_id, run.version + int(changed), generation, status, changed
    )
    ledger.store(command, receipt, now)
    return receipt


__all__ = ["ControlReceipt", "PauseCommand", "RunControlPort", "PauseFacts", "PauseLedger", "stage_pause"]
