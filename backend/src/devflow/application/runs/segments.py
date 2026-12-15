"""Graph execution slots, durable request bindings and replay policy."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
import json
from typing import Any, Literal, Protocol

from contracts.validation import loads, validate
from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict
from devflow.application.common.serialization import request_digest
from devflow.application.runs.graph import DrainEvidence, GraphPosition
from devflow.application.runs.ports import GraphIdentity, RunRow

Operation = Literal["start", "advance", "resume", "apply_inputs"]


@dataclass(frozen=True)
class SegmentReservation:
    segment_id: str
    identity: GraphIdentity
    operation: Operation
    request_hash: str
    worker_id: str


class ReservationLedger(Protocol):
    def request_hash(self, segment_id: str) -> str | None: ...
    def unsettled(self, run_id: str) -> bool: ...
    def occupied(self) -> int: ...
    def latest_position(self, run_id: str) -> str | None: ...
    def step_count(self, run_id: str) -> int: ...
    def step_limit(self, run_id: str) -> int | None: ...
    def insert(self, reservation: SegmentReservation, document: str, now: str) -> None: ...


def segment_digest(identity: GraphIdentity, operation: Operation, request: dict[str, Any]) -> str:
    return request_digest({"operation": operation, "identity": asdict(identity), "request": request})


def prepare_reservation(
    identity: GraphIdentity,
    segment_id: str,
    operation: Operation,
    request: dict[str, Any],
    worker_id: str,
    *,
    has_check: bool,
) -> tuple[SegmentReservation, str]:
    validate("common.schema.json", segment_id, "Id", version=2)
    if operation not in ("start", "advance", "resume", "apply_inputs") or (
        operation in ("resume", "apply_inputs") and not has_check
    ):
        raise AdmissionDenied("WAIT_OR_INPUT_LEDGER_REQUIRED")
    document = json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(document.encode("utf-8")) > 1048576:
        raise ValueError("Graph request exceeds byte limit")
    digest = segment_digest(identity, operation, request)
    return SegmentReservation(segment_id, identity, operation, digest, worker_id), document


def reserve_segment(
    ledger: ReservationLedger,
    reservation: SegmentReservation,
    document: str,
    *,
    capacity: int,
    admit: Callable[[], None],
    before_insert: Callable[[], None],
    timestamp: Callable[[], str],
) -> None:
    """Stage a reservation only after the execution, capacity and ledger gates pass."""
    existing = ledger.request_hash(reservation.segment_id)
    if existing is not None:
        if existing != reservation.request_hash:
            raise IdempotencyConflict("Graph segment is already bound to another request")
        raise AdmissionDenied("GRAPH_SEGMENT_ALREADY_RESERVED")
    admit()
    run_id = reservation.identity.run_id
    if ledger.unsettled(run_id):
        raise AdmissionDenied("GRAPH_SEGMENT_UNSETTLED")
    if ledger.occupied() >= capacity:
        raise AdmissionDenied("EXECUTION_CAPACITY")
    if reservation.operation != "start":
        previous = ledger.latest_position(run_id)
        if previous is None or loads(previous) != loads(document).get("expected"):
            raise AdmissionDenied("GRAPH_POSITION_CONFLICT")
    used = ledger.step_count(run_id)
    if reservation.operation == "start" and used:
        raise AdmissionDenied("GRAPH_ALREADY_STARTED")
    limit = ledger.step_limit(run_id)
    if limit is not None and used >= limit:
        raise AdmissionDenied("GRAPH_BUDGET_EXHAUSTED")
    before_insert()
    ledger.insert(reservation, document, timestamp())


class SettlementLedger(Protocol):
    def segment(self, segment_id: str) -> RunRow | None: ...
    def owner(self, run_id: str) -> RunRow | None: ...
    def settle(self, segment_id: str, position: str, drain: str, now: str) -> None: ...
    def mark_unknown(self, reservation: SegmentReservation, error_code: str, now: str) -> bool: ...
    def recover(self, run_id: str, previous: str, now: str) -> None: ...


def verify_drain(reservation: SegmentReservation, position: GraphPosition, drain: DrainEvidence) -> None:
    if (
        position.identity != reservation.identity
        or drain.identity != reservation.identity
        or not drain.driver_stopped
        or not drain.writers_stopped
        or drain.pending_writes != 0
        or drain.write_failures != 0
        or drain.checkpoint_id != position.checkpoint_id
    ):
        raise AdmissionDenied("GRAPH_DRAIN_UNVERIFIED")


def _current_owner(ledger: SettlementLedger, reservation: SegmentReservation) -> RunRow:
    row = ledger.owner(reservation.identity.run_id)
    if row is None or (row["execution_epoch"], row["worker_id"]) != (
        reservation.identity.execution_epoch,
        reservation.worker_id,
    ):
        raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")
    return row


def settle_segment(
    ledger: SettlementLedger,
    reservation: SegmentReservation,
    worker_id: str,
    position: str,
    drain: str,
    timestamp: Callable[[], str],
) -> bool:
    """Return false for exact replay so the caller does not checkpoint activity twice."""
    row = ledger.segment(reservation.segment_id)
    if (
        reservation.worker_id != worker_id
        or row is None
        or (
            row["run_id"],
            row["execution_epoch"],
            row["worker_id"],
            row["request_hash"],
            row["operation"],
        )
        != (
            reservation.identity.run_id,
            reservation.identity.execution_epoch,
            reservation.worker_id,
            reservation.request_hash,
            reservation.operation,
        )
    ):
        raise AdmissionDenied("GRAPH_SEGMENT_MISMATCH")
    _current_owner(ledger, reservation)
    if row["status"] == "settled":
        if row["position"] == position and row["drain"] == drain:
            return False
        raise IdempotencyConflict("Graph segment already has different settled evidence")
    ledger.settle(reservation.segment_id, position, drain, timestamp())
    return True


def mark_unknown(
    ledger: SettlementLedger,
    reservation: SegmentReservation,
    worker_id: str,
    error_code: str,
    timestamp: Callable[[], str],
) -> None:
    """Keep the slot occupied and stage recovery in the same transaction."""
    if reservation.worker_id != worker_id or not ledger.mark_unknown(reservation, error_code, timestamp()):
        raise AdmissionDenied("GRAPH_SEGMENT_MISMATCH")
    row = _current_owner(ledger, reservation)
    if row["status"] in ("running", "waiting_approval", "waiting_input", "cancelling"):
        ledger.recover(reservation.identity.run_id, row["status"], timestamp())


def completed_position(row: RunRow | None, digest: str) -> str | None:
    if row is None:
        return None
    if row["request_hash"] != digest:
        raise IdempotencyConflict("Graph segment is already bound to another request")
    if row["status"] != "settled":
        raise AdmissionDenied("GRAPH_SEGMENT_UNSETTLED")
    return str(row["position"])
