"""Immutable successor adoption facts, never a live graph or sending permit."""

from hashlib import sha256
from typing import cast

from contracts.validation import loads, validate
from devflow.agent.documents.agent import encode_agent_document
from devflow.agent.documents.compaction_link import decode_compaction_link_document, encode_compaction_link_document
from devflow.agent.documents.graph import decode_graph_document
from devflow.context.builder import canonical_bytes
from devflow.application.context.adoption import (
    AdoptedSuccessor as AdoptedSuccessor, CORRUPT as CORRUPT, FORMAT as FORMAT,
    adoption_binding as adoption_binding, adoption_command as adoption_command, segment_binding as segment_binding,
)
from devflow.infrastructure.sqlite.repositories import compaction, model_steps
from devflow.infrastructure.sqlite.repositories.graph_segments import read_segment_evidence
from devflow.infrastructure.sqlite.repositories.runs import configuration
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.runtime.compaction_records import _object
from devflow.runtime.compaction_successor_records import require_successor_record
from devflow.runtime.logical_steps import LogicalModelSteps, successor_preparation_command
from devflow.agent.ports import ModelRoleRequest
from devflow.agent.state.compaction_link import PreparedCompactionLink, StoppedCompactionLink
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits


def _load(tx: SqliteUnitOfWork, identity: GraphIdentity, request: ModelRoleRequest) -> AdoptedSuccessor | None:
    row = compaction.adoption_by_successor(tx, request.request_id)
    scope = "compaction_adoption:" + identity.run_id
    if row is None:
        if compaction.has_receipt(tx, scope, request.request_id):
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
    config = configuration(tx, identity.run_id)
    if config is None:
        raise StorageError(CORRUPT)
    maximum = read_run_limits(tx, identity.run_id).max_loops
    if maximum is None:
        raise StorageError(CORRUPT)
    try:
        original_preparation = LogicalModelSteps.read_receipt(tx, identity, request,
            document=successor_preparation_command(record.successor, config["config_hash"]), maximum=maximum)
    except StorageError as error:
        raise StorageError(CORRUPT) from error
    if original_preparation != link.preparation:
        raise StorageError(CORRUPT)
    segment = read_segment_evidence(tx, row["graph_segment_id"])
    step = model_steps.find(tx, identity.run_id, row["model_step_id"])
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
