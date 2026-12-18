"""Compatibility exports for application-owned validation tool calls."""

from __future__ import annotations

from typing import Any

from devflow.application.tool_execution.validation_calls import (
    ValidationToolCalls,
    selector_arguments,
    verify_validation_mapping as _verify_validation_mapping,
)
from devflow.runtime.workspace_validation import (
    FrozenRunValidation,
    WorkspaceValidationPolicies,
    frozen_validation_for,
)


class WorkspaceValidationPolicyAdapter:
    """Adapt the legacy policy service and its SQLite UoW to the application port."""

    def __init__(self, policies: WorkspaceValidationPolicies) -> None:
        self._policies = policies
        self.database = policies.database
        self.scheduler = policies.scheduler
        self.store = policies.store

    def frozen_for(self, transaction: Any, run_id: str) -> FrozenRunValidation | None:
        return self._policies.frozen_for(transaction, run_id)


class _ReplayValidationPolicyReader:
    def frozen_for(self, transaction: Any, run_id: str) -> FrozenRunValidation | None:
        return frozen_validation_for(transaction, run_id)


def verify_validation_mapping(
    transaction: Any,
    request: dict[str, Any],
    value: dict[str, Any],
    call_id: str,
    invocation: dict[str, Any],
) -> None:
    """Keep the historical helper signature while delegating to the application use case."""
    _verify_validation_mapping(
        _ReplayValidationPolicyReader(), transaction, request, value, call_id, invocation
    )


__all__ = [
    "ValidationToolCalls",
    "WorkspaceValidationPolicyAdapter",
    "selector_arguments",
    "verify_validation_mapping",
]
