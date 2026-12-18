"""Verify the reserved graph position required for compaction dispatch."""

from dataclasses import asdict
from typing import cast

from contracts.validation import loads
from devflow.agent.graph_documents import decode_graph_document
from devflow.application.runs.graph import GraphIdentity, GraphPosition
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.common.serialization import request_digest
from devflow.application.runs.ports import RunRow
from devflow.context.builder import canonical_bytes


def require_compaction_origin(
    row: RunRow | None,
    identity: GraphIdentity,
    worker_id: str,
    *,
    node: str,
    expected: GraphPosition | None,
) -> GraphPosition:
    """Verify persisted reservation evidence before checking live saver ownership."""
    if row is None or (row["status"], row["operation"], row["execution_epoch"], row["worker_id"]) != (
        "reserved",
        "advance",
        identity.execution_epoch,
        worker_id,
    ):
        raise AdmissionDenied("COMPACTION_GRAPH_ORIGIN_REQUIRED")
    try:
        request = loads(row["request"])
        position = cast(
            GraphPosition, decode_graph_document(canonical_bytes(request["expected"]), expected_type=GraphPosition)
        )
        if set(request) != {"expected"} or row["request_hash"] != request_digest(
            {"identity": asdict(identity), "operation": "advance", "request": request}
        ):
            raise StorageError("COMPACTION_GRAPH_ORIGIN_CORRUPT")
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise StorageError("COMPACTION_GRAPH_ORIGIN_CORRUPT") from error
    if (
        position.identity != identity
        or position.kind != "boundary"
        or position.waits
        or not position.tasks
        or position.tasks[-1].node != node
        or expected is not None
        and position != expected
    ):
        raise AdmissionDenied("COMPACTION_GRAPH_ORIGIN_REQUIRED")
    return position
