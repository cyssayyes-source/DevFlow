"""Selection constraints for compacting contiguous formal history."""

from collections.abc import Sequence
from typing import Any

from devflow.application.common.errors import AdmissionDenied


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
