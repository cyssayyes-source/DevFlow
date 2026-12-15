"""Dispatch failure handling before and after a durable reservation."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from contracts.validation import ContractError
from devflow.application.common.errors import AdmissionDenied
from devflow.application.tool_execution.settle import ToolCallResult
from devflow.workspaces.models import WorkspaceError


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
