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
from devflow.context.compaction_formal import VALIDATION_STATUSES
from devflow.context.compaction_selection_port import (
    CompactionSourceSelection, SelectedFormalResult, SelectedHistoricalUser,
)


POLICY_ID = "formal-history-source-selection.v1"
TURN_POLICY_ID = "closed-turn-source-selection.v2"
SELECTION_CORRUPT = "COMPACTION_SELECTION_CORRUPT"


def require_complete_turns(units: Sequence[SelectedFormalResult]) -> None:
    """Each terminal Run contributes its trigger, applied inputs and one final result in order."""
    def require(condition: bool) -> None:
        if not condition:
            raise AdmissionDenied("COMPACTION_COMPLETE_TURNS_REQUIRED")

    require(0 < len(units) <= 128)
    require(len({unit.unit_id for unit in units}) == len(units))
    require(len({unit.message_id for unit in units}) == len(units))
    closed: set[str] = set()
    applications: set[str] = set()
    validation: str | None = None
    opened: tuple[str, str] | None = None
    for ordinal, unit in enumerate(units, start=units[0].ordinal):
        require(unit.ordinal == ordinal and unit.message_id == unit.source.source_id
                and unit.message_version == unit.source.version and unit.size_bytes > 0
                and bool(unit.origin_run_id) and unit.origin_status in {"succeeded", "failed", "cancelled"})
        origin = unit.origin_run_id, unit.origin_status
        if isinstance(unit, SelectedHistoricalUser):
            if unit.input_entry_id is None:
                require(opened is None and unit.origin_run_id not in closed)
                require(unit.validation_status is None or unit.validation_status in VALIDATION_STATUSES)
                validation = unit.validation_status
                opened = origin
            else:
                require(unit.validation_status == validation)
                require(opened == origin and type(unit.input_entry_id) is str
                        and bool(unit.input_entry_id.strip()) and unit.input_entry_id not in applications)
                applications.add(unit.input_entry_id)
        else:
            require(type(unit) is SelectedFormalResult and opened == origin)
            closed.add(unit.origin_run_id)
            opened = None
    require(opened is None and bool(closed))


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
