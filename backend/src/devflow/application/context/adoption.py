"""Validate and serialize the evidence required to adopt a stopped successor."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any, cast

from contracts.validation import loads
from devflow.agent.compaction_link_documents import encode_compaction_link_document
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.state.compaction_link import PreparedCompactionLink, StoppedCompactionLink
from devflow.application.runs.graph import DrainEvidence
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.common.serialization import request_digest
from devflow.application.runs.ports import RunRow
from devflow.context.builder import canonical_bytes


FORMAT = "devflow.compaction-adoption.v1"
CORRUPT = "COMPACTION_ADOPTION_CORRUPT"


@dataclass(frozen=True, slots=True)
class AdoptedSuccessor:
    proof: StoppedCompactionLink
    segment_id: str
    binding_sha256: str
    adoption_ref: str


def adoption_command(link: PreparedCompactionLink) -> dict[str, Any]:
    return {"format": FORMAT, "link": loads(encode_compaction_link_document(link))}


def segment_binding(row: RunRow, proof: StoppedCompactionLink) -> dict[str, Any]:
    """Validate one original settled segment without requiring it to be latest."""
    identity = proof.position.identity
    request = {"expected": loads(encode_graph_document(proof.origin))}
    position = encode_graph_document(proof.position)
    try:
        drain_bytes = row["drain"].encode()
        drain = cast(
            DrainEvidence, decode_graph_document(drain_bytes, expected_type=DrainEvidence, expected_identity=identity)
        )
        if (
            row["run_id"] != identity.run_id
            or row["execution_epoch"] != identity.execution_epoch
            or row["operation"] != "advance"
            or row["status"] != "settled"
            or row["request"] != canonical_bytes(request).decode()
            or row["request_hash"]
            != request_digest({"operation": "advance", "identity": asdict(identity), "request": request})
            or row["position"].encode() != position
            or encode_graph_document(drain) != drain_bytes
            or proof.origin.identity != identity
            or proof.link.preparation.identity != identity
            or not drain.driver_stopped
            or not drain.writers_stopped
            or drain.pending_writes != 0
            or drain.write_failures != 0
            or drain.checkpoint_id != proof.position.checkpoint_id
        ):
            raise StorageError(CORRUPT)
        return {
            "id": row["id"],
            "worker_id": row["worker_id"],
            "execution_epoch": row["execution_epoch"],
            "request_hash": row["request_hash"],
            "position_sha256": sha256(position).hexdigest(),
            "drain_sha256": sha256(drain_bytes).hexdigest(),
        }
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(CORRUPT) from error


def adoption_binding(proof: StoppedCompactionLink, segment: dict[str, Any], step_request_hash: str) -> dict[str, Any]:
    return {
        **adoption_command(proof.link),
        "origin": loads(encode_graph_document(proof.origin)),
        "position": loads(encode_graph_document(proof.position)),
        "segment": segment,
        "step_request_hash": step_request_hash,
    }


def require_unsent_successor(step: RunRow, has_attempt: Callable[[], bool]) -> None:
    if (
        step["status"] != "prepared"
        or step["current_attempt_id"] is not None
        or step["accepted_attempt_id"] is not None
        or step["response_ref"] is not None
        or has_attempt()
    ):
        raise AdmissionDenied("COMPACTION_SUCCESSOR_ALREADY_SENT")
