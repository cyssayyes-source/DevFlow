"""Compatibility exports for workspace checkpoint recovery capabilities."""

from devflow.application.workspace_protection.checkpoint import (
    CheckpointAbsence,
    CheckpointAbsencePort,
)

__all__ = ["CheckpointAbsence", "CheckpointAbsencePort"]
