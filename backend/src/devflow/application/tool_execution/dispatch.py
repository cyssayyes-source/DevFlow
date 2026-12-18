"""Dispatch failure handling before and after a durable reservation."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, cast

from contracts.validation import ContractError
from devflow.application.common.errors import AdmissionDenied
from devflow.application.tool_execution.settle import ToolCallResult
from devflow.workspaces.models import WorkspaceError
from devflow.tools.types import ArtifactRef as WireRef


@dataclass(slots=True)
class Dispatch:
    planned: bool = False
    reservation_id: str | None = None
    handler_entered: bool = False

    def disposition(self, code: str) -> Literal["denied", "cancelled"]:
        if self.reservation_id is not None or code in {
            "TOOL_CANCELLED", "TOOL_LOCAL_STOPPING", "RUN_STOPPING",
        }:
            return "cancelled"
        return "denied"


def not_started_evidence(
    request: dict[str, Any], dispatch: Dispatch, reason_code: str,
) -> dict[str, object]:
    """Build bounded evidence facts for a call that never entered its adapter."""
    return {
        "call_id": request["call_id"],
        "request_hash": request.get("request_hash"),
        "reservation_id": dispatch.reservation_id,
        "handler_entered": False,
        "reason_code": reason_code,
    }


def not_started_result(
    request: dict[str, Any], dispatch: Dispatch, reason_code: str, evidence_ref: WireRef,
) -> dict[str, Any]:
    """Build the durable not-started disposition after evidence publication."""
    return cast(dict[str, Any], {
        "kind": "not_started",
        "call_id": request["call_id"],
        "tool": request["tool"],
        "status": dispatch.disposition(reason_code),
        "reason_code": reason_code,
        "evidence_ref": evidence_ref,
    })


async def dispatch_call(
    *,
    validation: bool,
    execute: Callable[[Dispatch], Awaitable[ToolCallResult]],
    known: Callable[[], ToolCallResult | None],
    not_started: Callable[[Dispatch, str], Awaitable[ToolCallResult]],
) -> ToolCallResult:
    state = Dispatch()
    try:
        return await execute(state)
    except (AdmissionDenied, WorkspaceError, ContractError) as error:
        # Validation owns its settlement once the native handler has entered.
        if validation and state.handler_entered:
            raise
        if validation and state.reservation_id is not None:
            return await not_started(state, error.code)
        receipt = known()
        if receipt is not None:
            return receipt
        if not state.planned or state.handler_entered:
            raise
        return await not_started(state, error.code)
