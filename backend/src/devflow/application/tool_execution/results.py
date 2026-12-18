"""Validate native observation results before runtime-owned publication."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from contracts.validation import ContractError
from devflow.tools.native_types import NativeObservation
from devflow.tools.types import AdapterResult, ArtifactRef as WireRef, ToolRef
from devflow.tools.validation import canonical_bytes


_NATIVE_SCHEMAS = {
    "list_files": "ListFilesData",
    "read_file": "ReadFileData",
    "search_text": "SearchTextData",
}


def validate_native_observation(
    operation: str,
    observation: NativeObservation,
    *,
    output_validator: Callable[[dict[str, Any]], None],
    max_result_bytes: int,
    max_artifact_bytes: int,
) -> None:
    """Check native handler facts and bounded evidence without publishing them."""
    if type(observation) is not NativeObservation or type(observation.truncated) is not bool:
        raise ContractError("Invalid native observation")
    if type(observation.data) is not dict:
        raise ContractError("Successful native observation requires data")
    if operation in _NATIVE_SCHEMAS:
        output_validator(observation.data)
    canonical_bytes(observation.data, max_result_bytes)
    canonical_bytes(observation.evidence, max_artifact_bytes)


def successful_observation_result(
    call_id: str,
    tool: ToolRef,
    observation: NativeObservation,
    data_ref: WireRef,
    evidence_ref: WireRef,
) -> AdapterResult:
    """Build a completed success envelope from validated observation facts."""
    return cast(AdapterResult, {
        "kind": "completed",
        "call_id": call_id,
        "tool": tool,
        "outcome": "succeeded",
        "data_ref": data_ref,
        "evidence_ref": evidence_ref,
        "error_code": None,
        "truncated": observation.truncated,
    })
