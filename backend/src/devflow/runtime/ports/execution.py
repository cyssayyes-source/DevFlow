"""Compatibility exports for application-owned execution ports."""

from devflow.application.tool_execution.ports import (
    ExecutionBackend,
    ExecutionCapabilities,
    ExecutionError,
    ExecutionOutput,
    ExecutionReservation,
    ExecutionSpec,
    ExecutionWorkspace,
    ProcessIdentity,
    ProcessObservation,
    ReservationVerifier,
)

__all__ = [
    "ExecutionBackend",
    "ExecutionCapabilities",
    "ExecutionError",
    "ExecutionOutput",
    "ExecutionReservation",
    "ExecutionSpec",
    "ExecutionWorkspace",
    "ProcessIdentity",
    "ProcessObservation",
    "ReservationVerifier",
]
