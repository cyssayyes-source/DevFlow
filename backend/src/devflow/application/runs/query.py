"""Check immutable Run facts before projecting or returning them."""

from typing import Any, cast

from contracts.validation import loads
from devflow.application.common.errors import RunCreationError
from devflow.application.runs.ports import RunRow
from devflow.application.runs.projections import run_projection
from devflow.application.runs.snapshots import snapshot_hash


def configuration(row: RunRow | None) -> dict[str, Any]:
    if row is None:
        raise RunCreationError("RUN_CONFIGURATION_UNAVAILABLE")
    if snapshot_hash(row["config_snapshot"]) != row["config_hash"]:
        raise RunCreationError("RUN_CONFIGURATION_CORRUPT")
    return cast(dict[str, Any], loads(row["config_snapshot"]))


def project(row: RunRow | None) -> dict[str, Any]:
    if row is None:
        raise RunCreationError("RUN_CONFIGURATION_UNAVAILABLE")
    return run_projection(row, configuration(row))


def input_snapshot(row: RunRow | None) -> dict[str, Any]:
    if row is None or snapshot_hash(row["input_snapshot"]) != row["input_hash"]:
        raise RunCreationError("RUN_INPUT_UNAVAILABLE")
    return cast(dict[str, Any], loads(row["input_snapshot"]))
