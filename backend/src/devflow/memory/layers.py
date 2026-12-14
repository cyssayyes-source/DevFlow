"""Immutable contracts for the three memory layers.

The objects in this module are projections of existing authoritative sources.
They do not own persistence and deliberately expose no mutation operations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Literal, Mapping

from devflow.memory.models import MemoryScope

MemorySelectionReason = Literal["exact", "fts_keyword", "vector"]
MemoryTrustLabel = Literal["reference_only", "confirmed"]


def _bounded_text(value: str, name: str, maximum: int = 512) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"{name} must be a non-empty bounded string")
    return value


def _bounded_id(value: str, name: str) -> str:
    return _bounded_text(value, name, 256)


def _non_negative(value: int, name: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


@dataclass(frozen=True, slots=True)
class WorkingMemoryProjection:
    """Rebuildable facts needed for one model call in one Run."""

    run_id: str
    role: str
    goal: str
    constraints: tuple[str, ...] = ()
    accepted_plan: tuple[str, ...] = ()
    unfinished_steps: tuple[str, ...] = ()
    recent_tool_facts: tuple[str, ...] = ()
    pending_questions: tuple[str, ...] = ()
    validation_refs: tuple[str, ...] = ()
    source_versions: tuple[str, ...] = ()
    budget_metadata: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _bounded_id(self.run_id, "run_id")
        _bounded_text(self.role, "role", 64)
        _bounded_text(self.goal, "goal", 16_384)
        for name in (
            "constraints", "accepted_plan", "unfinished_steps", "recent_tool_facts",
            "pending_questions", "validation_refs", "source_versions",
        ):
            values = getattr(self, name)
            if not isinstance(values, tuple) or len(values) > 256:
                raise ValueError(f"{name} must be a bounded tuple")
            if any(not isinstance(item, str) or not item.strip() or len(item) > 16_384 for item in values):
                raise ValueError(f"{name} contains invalid text")
        metadata = self.budget_metadata
        if not isinstance(metadata, Mapping) or len(metadata) > 32:
            raise ValueError("budget_metadata must be a bounded mapping")
        if any(not isinstance(key, str) or not key.strip() or not isinstance(value, int) or value < 0
               for key, value in metadata.items()):
            raise ValueError("budget_metadata must contain non-negative integer values")
        object.__setattr__(self, "budget_metadata", MappingProxyType(dict(metadata)))


@dataclass(frozen=True, slots=True)
class ShortTermMemorySnapshot:
    """Read-only Session continuity assembled from messages and checkpoints."""

    session_id: str
    run_id: str
    input_cursor: tuple[int, int]
    selected_message_refs: tuple[str, ...]
    partial_message_refs: tuple[str, ...] = ()
    message_cursor: str | None = None
    recent_events: tuple[str, ...] = ()
    summary_refs: tuple[str, ...] = ()
    summary_manifest_ref: str | None = None
    checkpoint_ref: str | None = None
    checkpoint_version: str | None = None
    coverage: tuple[int, int] | None = None
    source_hash: str = ""

    def __post_init__(self) -> None:
        _bounded_id(self.session_id, "session_id")
        _bounded_id(self.run_id, "run_id")
        if (not isinstance(self.input_cursor, tuple) or len(self.input_cursor) != 2
                or any(type(value) is not int or value < 0 for value in self.input_cursor)):
            raise ValueError("input_cursor must contain applied input sequence and context revision")
        if self.message_cursor is not None:
            _bounded_id(self.message_cursor, "message_cursor")
        for name in ("selected_message_refs", "partial_message_refs", "recent_events", "summary_refs"):
            values = getattr(self, name)
            if not isinstance(values, tuple) or len(values) > 512:
                raise ValueError(f"{name} must be a bounded tuple")
            if any(not isinstance(item, str) or not item.strip() or len(item) > 256 for item in values):
                raise ValueError(f"{name} contains invalid reference")
        if not set(self.partial_message_refs).issubset(self.selected_message_refs):
            raise ValueError("Partial messages must belong to the selected page")
        if bool(self.summary_refs) != (self.summary_manifest_ref is not None):
            raise ValueError("Summary requires a manifest")
        if self.summary_manifest_ref is not None:
            _bounded_id(self.summary_manifest_ref, "summary_manifest_ref")
        if (self.checkpoint_ref is None) != (self.checkpoint_version is None):
            raise ValueError("Checkpoint requires a version")
        if self.checkpoint_version is not None:
            _bounded_id(self.checkpoint_version, "checkpoint_version")
        if self.checkpoint_ref is not None:
            _bounded_id(self.checkpoint_ref, "checkpoint_ref")
        if self.coverage is not None:
            if (not isinstance(self.coverage, tuple) or len(self.coverage) != 2
                    or any(type(value) is not int for value in self.coverage)
                    or self.coverage[0] < 0 or self.coverage[1] < self.coverage[0]):
                raise ValueError("coverage must be an ordered non-negative range")
        if self.source_hash and (not isinstance(self.source_hash, str) or len(self.source_hash) > 128):
            raise ValueError("source_hash is invalid")


@dataclass(frozen=True, slots=True)
class LongTermMemoryReference:
    """A validated long-term memory result ready for Context selection."""

    memory_id: str
    revision: int
    validity_version: int
    scope: MemoryScope
    title: str
    content: str
    selection_reason: MemorySelectionReason
    source_hash: str
    evidence_class: str = "user_asserted"
    trust_label: MemoryTrustLabel = "reference_only"
    expires_at: datetime | None = None

    def __post_init__(self) -> None:
        _bounded_id(self.memory_id, "memory_id")
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("revision must be positive")
        _non_negative(self.validity_version, "validity_version")
        if not isinstance(self.scope, MemoryScope):
            raise TypeError("scope must be a MemoryScope")
        _bounded_text(self.title, "title", 512)
        _bounded_text(self.content, "content", 65_536)
        _bounded_text(self.source_hash, "source_hash", 256)
        _bounded_text(self.evidence_class, "evidence_class", 64)
