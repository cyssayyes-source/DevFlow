"""Immutable successor adoption facts, never a live graph or sending permit."""

from dataclasses import asdict, dataclass
from hashlib import sha256
import sqlite3
from typing import Any, cast

from contracts.validation import loads, validate
from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.compaction_link_documents import decode_compaction_link_document, encode_compaction_link_document
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.runtime.compaction_records import _object
from devflow.runtime.compaction_successor_records import require_successor_record
from devflow.runtime.logical_steps import LogicalModelSteps, successor_preparation_command
from devflow.agent.ports import ModelRoleRequest
from devflow.agent.state.compaction_link import PreparedCompactionLink, StoppedCompactionLink
from devflow.agent.state.ports import DrainEvidence, GraphIdentity, GraphPosition
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits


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


def segment_binding(row: sqlite3.Row, proof: StoppedCompactionLink) -> dict[str, Any]:
    """Validate one original settled segment without requiring it to be latest."""
    identity = proof.position.identity
    request = {"expected": loads(encode_graph_document(proof.origin))}
    position = encode_graph_document(proof.position)
    try:
        drain_bytes = row["drain"].encode()
        drain = cast(DrainEvidence, decode_graph_document(drain_bytes,
            expected_type=DrainEvidence, expected_identity=identity))
        if (row["run_id"] != identity.run_id or row["execution_epoch"] != identity.execution_epoch
                or row["operation"] != "advance" or row["status"] != "settled"
                or row["request"] != canonical_bytes(request).decode()
                or row["request_hash"] != request_digest({"operation": "advance", "identity": asdict(identity),
                                                          "request": request})
                or row["position"].encode() != position or encode_graph_document(drain) != drain_bytes
                or proof.origin.identity != identity or proof.link.preparation.identity != identity
                or not drain.driver_stopped or not drain.writers_stopped
                or drain.pending_writes != 0 or drain.write_failures != 0
                or drain.checkpoint_id != proof.position.checkpoint_id):
            raise StorageError(CORRUPT)
        return {"id": row["id"], "worker_id": row["worker_id"], "execution_epoch": row["execution_epoch"],
            "request_hash": row["request_hash"], "position_sha256": sha256(position).hexdigest(),
            "drain_sha256": sha256(drain_bytes).hexdigest()}
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        raise StorageError(CORRUPT) from error


def adoption_binding(proof: StoppedCompactionLink, segment: dict[str, Any],
                     step_request_hash: str) -> dict[str, Any]:
    return {**adoption_command(proof.link), "origin": loads(encode_graph_document(proof.origin)),
        "position": loads(encode_graph_document(proof.position)), "segment": segment,
        "step_request_hash": step_request_hash}


def _load(tx: SqliteUnitOfWork, identity: GraphIdentity, request: ModelRoleRequest) -> AdoptedSuccessor | None:
    row = tx.execute("SELECT * FROM compaction_adoptions WHERE successor_id=?", (request.request_id,)).fetchone()
    scope = "compaction_adoption:" + identity.run_id
    if row is None:
        if tx.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?",
                      (scope, request.request_id)).fetchone():
            raise StorageError(CORRUPT)
        return None
    validate("common.schema.json", row["created_at"], "Timestamp", version=2)
    value = _object(row["binding"], row["binding_hash"])
    if set(value) != {"format", "link", "origin", "position", "segment", "step_request_hash"} or value["format"] != FORMAT:
        raise StorageError(CORRUPT)
    link_bytes = canonical_bytes(value["link"])
    link = cast(PreparedCompactionLink, decode_compaction_link_document(link_bytes, expected_type=PreparedCompactionLink))
    origin = cast(GraphPosition, decode_graph_document(canonical_bytes(value["origin"]),
        expected_type=GraphPosition, expected_identity=identity))
    position = cast(GraphPosition, decode_graph_document(canonical_bytes(value["position"]),
        expected_type=GraphPosition, expected_identity=identity))
    proof = StoppedCompactionLink(position, origin, link)
    record = require_successor_record(tx, identity, request)
    if (row["run_id"] != identity.run_id or link.successor != record.successor
            or link.preparation.request != request or row["model_step_id"] != link.preparation.step.model_step_id
            or sha256(link_bytes).hexdigest() != row["link_hash"]):
        raise StorageError(CORRUPT)
    configuration = tx.execute("SELECT config_hash FROM run_configurations WHERE run_id=?", (identity.run_id,)).fetchone()
    if configuration is None:
        raise StorageError(CORRUPT)
    maximum = read_run_limits(tx, identity.run_id).max_loops
    if maximum is None:
        raise StorageError(CORRUPT)
    try:
        original_preparation = LogicalModelSteps.read_receipt(tx, identity, request,
            document=successor_preparation_command(record.successor, configuration[0]), maximum=maximum)
    except StorageError as error:
        raise StorageError(CORRUPT) from error
    if original_preparation != link.preparation:
        raise StorageError(CORRUPT)
    segment = tx.execute("SELECT * FROM graph_segments WHERE id=?", (row["graph_segment_id"],)).fetchone()
    step = tx.execute("SELECT * FROM model_steps WHERE run_id=? AND id=?",
                      (identity.run_id, row["model_step_id"])).fetchone()
    if segment is None or step is None:
        raise StorageError(CORRUPT)
    prepared = link.preparation.step
    if ((step["request_id"], step["id"], step["role"], step["input_artifact_id"], step["input_hash"]) != (
            prepared.request_id, prepared.model_step_id, prepared.role, prepared.input_ref, prepared.input_sha256)
            or step["request_id"] != request.request_id or step["basis"].encode() != encode_agent_document(record.basis)):
        raise StorageError(CORRUPT)
    fingerprint = request_digest({"request": loads(step["request"]), "basis": loads(step["basis"]),
        "role": step["role"], "schema": step["expected_output_schema"],
        "bound": step["input_bound"], "counter": step["counter_version"]})
    expected = adoption_binding(proof, segment_binding(segment, proof), fingerprint)
    if (encode_compaction_link_document(link) != link_bytes or fingerprint != step["request_hash"]
            or canonical_bytes(value) != canonical_bytes(expected)):
        raise StorageError(CORRUPT)
    prior = tx.find_receipt(scope, request.request_id, adoption_command(link))
    reference = "compaction_adoption_" + row["binding_hash"]
    response = {"binding": value, "sha256": row["binding_hash"], "adoption_ref": reference}
    if (prior is None or prior.response_status != 201 or prior.created_at != row["created_at"]
            or canonical_bytes(prior.response_body) != canonical_bytes(response)):
        raise StorageError(CORRUPT)
    return AdoptedSuccessor(proof, row["graph_segment_id"], row["binding_hash"], reference)


def load_adoption_record(tx: SqliteUnitOfWork, identity: GraphIdentity,
                         request: ModelRoleRequest) -> AdoptedSuccessor | None:
    """Read historical metadata and logical receipt; current sources need separate checks.

    In particular, an existing adoption remains readable after the original
    step sends. This function neither inspects the live saver nor requires an
    unsent step, latest segment, or current owner.
    """
    try:
        return _load(tx, identity, request)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, IdempotencyConflict) as error:
        raise StorageError(CORRUPT) from error
