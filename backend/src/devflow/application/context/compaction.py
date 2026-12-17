"""Selection constraints for compacting contiguous formal history."""

from collections.abc import Sequence
from dataclasses import asdict
from hashlib import sha256
from typing import Any

from contracts.validation import loads
from devflow.agent.ports import ModelRoleRequest
from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.common.ports import CommandReceipt
from devflow.application.runs.ports import GraphIdentity, RunRow
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_selection_port import CompactionSourceSelection


POLICY_ID = "formal-history-source-selection.v1"
SELECTION_CORRUPT = "COMPACTION_SELECTION_CORRUPT"


def contiguous_indices(units: Sequence[dict[str, Any]], unit_ids: tuple[str, ...]) -> list[int]:
    indices = [index for index, unit in enumerate(units) if unit["unit_id"] in unit_ids]
    if (
        not indices
        or len(indices) != len(unit_ids)
        or indices != list(range(indices[0], indices[0] + len(indices)))
        or tuple(units[index]["unit_id"] for index in indices) != unit_ids
    ):
        raise AdmissionDenied("COMPACTION_CONTIGUOUS_UNITS_REQUIRED")
    return indices


def selection_command(identity: GraphIdentity, request: ModelRoleRequest, unit_ids: tuple[str, ...]) -> dict[str, Any]:
    return {
        "identity": asdict(identity),
        "request": asdict(request),
        "unit_ids": list(unit_ids),
        "policy_id": POLICY_ID,
    }


def selection_response(selection: CompactionSourceSelection) -> tuple[str, dict[str, Any]]:
    body = canonical_bytes({"format": "devflow.compaction-source-selection.v1", "selection": asdict(selection)})
    digest = sha256(body).hexdigest()
    return digest, {"sha256": digest, **loads(body)}


def require_matching_selection_receipt(receipt: CommandReceipt, response: dict[str, Any]) -> None:
    if receipt.response_status != 201 or canonical_bytes(receipt.response_body) != canonical_bytes(response):
        raise StorageError(SELECTION_CORRUPT)


def require_reserved_segment(rows: Sequence[RunRow], error_code: str) -> None:
    if len(rows) != 1 or rows[0]["status"] != "reserved" or rows[0]["finished_at"] is not None:
        raise AdmissionDenied(error_code)
