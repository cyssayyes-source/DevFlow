"""Persistence-independent results exchanged by protection use cases and adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class WorkspaceProtectionCleanup:
    revisions: tuple[str, ...]
    referenced_objects: frozenset[str]


@dataclass(frozen=True, slots=True)
class WorkspaceProtectionRollback:
    checkpoint: Any
    previous: Any
    busy: bool
    checkpoint_count: int


@dataclass(frozen=True, slots=True)
class WorkspaceCheckpointPosition:
    existing_id: str | None
    next_ordinal: int


ManifestFile = tuple[str, str, int, str, str | None, str | None]
