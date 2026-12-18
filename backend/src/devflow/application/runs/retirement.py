"""Verify graph ownership and durable segment evidence before releasing a Run."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
import hashlib
from typing import Any

from contracts.validation import loads
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.graph import DrainEvidence
from devflow.application.runs.ports import GraphIdentity, RunRow
from devflow.application.runs.segments import SegmentReservation


@dataclass
class OwnedSegment:
    reservation: SegmentReservation
    position_sha256: str | None = None
    drain_sha256: str | None = None
    driver_key: int | None = None
    stopped_proof: DrainEvidence | None = None
    never_dispatched: bool = False
    failure_code: str | None = None


def verified_drain(drain: DrainEvidence | None, identity: GraphIdentity) -> bool:
    return (
        drain is not None
        and drain.identity == identity
        and drain.driver_stopped is True
        and drain.writers_stopped is True
        and drain.pending_writes == 0
        and drain.write_failures == 0
    )


@dataclass(frozen=True, slots=True)
class DriverStop:
    """A finished cleanup task alone cannot prove that graph writers stopped."""

    operation_done: bool
    cleanup_done: bool
    proof: DrainEvidence | None

    def verified(self, identity: GraphIdentity) -> bool:
        return self.operation_done and self.cleanup_done and verified_drain(self.proof, identity)

    def matches_checkpoint(self, identity: GraphIdentity, checkpoint_id: str | None) -> bool:
        return self.verified(identity) and self.proof is not None and self.proof.checkpoint_id == checkpoint_id


@dataclass(frozen=True, slots=True)
class LocalRetirement:
    """Local evidence for a single owner, captured before reading persisted segments."""

    closed: bool
    drained: bool
    terminal_drained: bool
    confirmations_pending: bool
    work_pending: bool
    drivers: Mapping[int, DriverStop]

    def ready(self, identity: GraphIdentity, *, terminal: bool) -> bool:
        # A checkpoint mismatch can support termination but never ordinary retirement.
        return not self.work_pending and (
            not self.drivers or (terminal and all(driver.verified(identity) for driver in self.drivers.values()))
        )

    def require(self, identity: GraphIdentity, *, coordinator_closed: bool, quiescent: bool, terminal: bool) -> None:
        if quiescent:
            if coordinator_closed or self.closed or self.confirmations_pending:
                raise AdmissionDenied("GRAPH_QUIESCENCE_UNVERIFIED")
        elif not self.closed or not (self.terminal_drained if terminal else self.drained):
            raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
        if not self.ready(identity, terminal=terminal):
            raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")


def require_execution_identity(current: RunRow | None, identity: GraphIdentity, worker_id: str) -> None:
    if current is None or (
        current["execution_epoch"],
        current["worker_id"],
        current["graph_thread_id"],
        current["graph_version"],
        current["state_schema_version"],
    ) != (
        identity.execution_epoch,
        worker_id,
        identity.graph_thread_id,
        identity.graph_version,
        identity.state_schema_version,
    ):
        raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")


def failure_origin(
    identity: GraphIdentity,
    worker_id: str,
    segments: Mapping[str, OwnedSegment],
    evidence: Callable[[str], RunRow | None],
) -> dict[str, str]:
    """Only an error caught by the original driver can establish a failure cause."""
    for owned in segments.values():
        reservation = owned.reservation
        if owned.failure_code != "CONTEXT_LIMIT_EXCEEDED" or owned.driver_key is None:
            continue
        row = evidence(reservation.segment_id)
        if (
            row is not None
            and row["status"] == "unknown"
            and (row["run_id"], row["execution_epoch"], row["worker_id"], row["request_hash"], row["operation"])
            == (identity.run_id, identity.execution_epoch, worker_id, reservation.request_hash, reservation.operation)
        ):
            return {
                "segment_id": reservation.segment_id,
                "request_hash": reservation.request_hash,
                "error_code": owned.failure_code,
            }
    raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")


def retirement_facts(
    identity: GraphIdentity,
    worker_id: str,
    rows: Sequence[RunRow],
    segments: Mapping[str, OwnedSegment],
    *,
    terminal: bool,
    stopped_drivers: int,
    proofs: Mapping[int, DrainEvidence | None],
    encode_drain: Callable[[DrainEvidence], bytes],
) -> dict[str, Any]:
    """Unknown outcomes can support terminal cleanup only, never replay."""
    if len(rows) != len(segments):
        raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
    facts = []
    for row in rows:
        owned = segments.get(row["id"])
        if owned is None or row["status"] not in ({"settled", "unknown"} if terminal else {"settled"}):
            raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
        reservation = owned.reservation
        if (
            reservation.identity != identity
            or row["execution_epoch"] != identity.execution_epoch
            or row["worker_id"] != reservation.worker_id
            or reservation.worker_id != worker_id
            or row["operation"] != reservation.operation
            or row["request_hash"] != reservation.request_hash
        ):
            raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
        if row["status"] == "unknown":
            proof = (
                owned.stopped_proof if owned.driver_key is None else proofs.get(owned.driver_key, owned.stopped_proof)
            )
            if (not owned.never_dispatched and not verified_drain(proof, identity)) or (
                owned.never_dispatched and owned.driver_key is not None
            ):
                raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
            facts.append(
                {
                    "segment_id": row["id"],
                    "operation": reservation.operation,
                    "request_hash": reservation.request_hash,
                    "status": "unknown",
                    "error_code": row["error_code"],
                    "failure_code": owned.failure_code,
                    "never_dispatched": owned.never_dispatched,
                    "drain": None if proof is None else loads(encode_drain(proof)),
                }
            )
            continue
        if (
            row["position"] is None
            or row["drain"] is None
            or hashlib.sha256(row["position"].encode("utf-8")).hexdigest() != owned.position_sha256
            or hashlib.sha256(row["drain"].encode("utf-8")).hexdigest() != owned.drain_sha256
        ):
            raise AdmissionDenied("GRAPH_RETIREMENT_UNVERIFIED")
        facts.append(
            {
                "segment_id": row["id"],
                "operation": reservation.operation,
                "request_hash": reservation.request_hash,
                "position_sha256": owned.position_sha256,
                "drain_sha256": owned.drain_sha256,
            }
        )
    result = {
        "identity": asdict(identity),
        "worker_id": worker_id,
        "stopped_drivers": stopped_drivers,
        "segments": facts,
    }
    if terminal:
        result["mode"] = "terminal_only"
    return result
