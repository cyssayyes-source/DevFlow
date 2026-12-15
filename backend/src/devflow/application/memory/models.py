"""Immutable value objects used by the explicit memory use cases."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

MemoryKind = Literal["user_preference", "project_convention", "task_experience"]
MemoryStatus = Literal["active", "superseded", "revoked"]
MemoryScopeType = Literal["user", "workspace"]
EvidenceClass = Literal["user_asserted"]


@dataclass(frozen=True, slots=True)
class WorkspaceBinding:
    workspace_id: str
    root: str
    root_identity: str
    policy_version: int | None
    policy_hash: str | None


@dataclass(frozen=True, slots=True)
class WorkspaceVersion:
    binding: WorkspaceBinding
    paths: tuple[str, ...]
    sha256: str


@dataclass(frozen=True, slots=True)
class MemoryScope:
    """The only boundary used for memory authorization and retrieval."""

    type: MemoryScopeType
    id: str


@dataclass(frozen=True, slots=True)
class MemoryAccess:
    """Authorization facts supplied by the trusted local caller.

    The backend currently has no user directory service. Callers that have an
    authenticated identity supply it here. Workspace IDs are the durable
    IDs returned by the workspace service, never paths or repository names.
    """

    user_id: str | None = None
    workspace_ids: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class MemorySource:
    kind: Literal["user_request"]
    ref: str
    sha256: str


@dataclass(frozen=True, slots=True)
class MemoryDetails:
    title: str
    content: str
    keywords: str = ""
    applies_when: str = ""
    expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    memory_id: str
    revision: int
    schema_version: int
    kind: MemoryKind
    scope: MemoryScope
    title: str
    content: str
    content_sha256: str
    keywords: str
    applies_when: str
    source: MemorySource
    evidence_class: EvidenceClass
    status: MemoryStatus
    validity_version: int
    verified_at: datetime | None
    expires_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class TerminalMemorySource:
    run_id: str
    event_seq: int
    event_version: int
    run_status: Literal["succeeded", "failed", "cancelled"]
    validation_status: str
    finished_at: str
    result_message_id: str
    result_version: int
    result_sha256: str
    sha256: str


@dataclass(frozen=True, slots=True)
class MemoryCandidate:
    id: str
    scope: MemoryScope
    details: MemoryDetails | None
    source: TerminalMemorySource
    workspace_sha256: str
    status: Literal["candidate", "accepted", "revoked"]
    review: Literal["add", "duplicate", "conflict", "closed"]
    related: tuple[str, int] | None
    created_at: datetime
    source_paths: tuple[str, ...] = ()
