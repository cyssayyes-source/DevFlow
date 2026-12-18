"""Deterministic adapter failure envelopes."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from devflow.tools.types import AdapterResult, ArtifactRef as WireRef
from devflow.tools.validation import canonical_bytes


def failure_result(
    request: dict[str, Any],
    outcome: str,
    code: str,
    *,
    put: Callable[[bytes, str], WireRef],
) -> AdapterResult:
    """Publish bounded evidence and data references for a known tool failure."""
    evidence = put(
        canonical_bytes({"call_id": request["call_id"], "error_code": code, "read_only": True}),
        "tool_evidence",
    )
    data = put(canonical_bytes({"data": None, "error_code": code}), "tool_data")
    return cast(AdapterResult, {
        "kind": "completed",
        "call_id": request["call_id"],
        "tool": request["tool"],
        "outcome": outcome,
        "data_ref": data,
        "evidence_ref": evidence,
        "error_code": code,
        "truncated": False,
    })
