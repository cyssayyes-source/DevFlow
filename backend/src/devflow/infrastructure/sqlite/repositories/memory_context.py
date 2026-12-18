"""Read bounded, accepted Memory sources for Context and workspace experiences."""

from datetime import datetime
import json
import sqlite3
from typing import Literal

from devflow.application.memory.models import MemoryScope, WorkspaceBinding
from devflow.application.memory.policy import timestamp
from devflow.infrastructure.sqlite.repositories.memory import SqlReader, recall_allowed, require_workspace
from devflow.infrastructure.sqlite.repositories.workspace_memory import binding as workspace_binding


_PROJECTION = """SELECT v.*, c.event_sha256, m.memory_id, m.revision, m.validity_version, m.title, m.content,
       m.content_sha256, m.expires_at, m.applies_when"""
_ELIGIBLE = """ FROM memory_candidates c
    JOIN memory_records m ON m.scope_type='workspace' AND m.scope_id=c.workspace_id
        AND m.memory_id=c.memory_id AND m.revision=c.memory_revision
    JOIN memory_terminal_run_sources v ON v.workspace_id=c.workspace_id AND v.run_id=c.run_id
        AND v.event_seq=c.event_seq"""
_FILTER = """ WHERE c.workspace_id=? AND c.workspace_sha256=? AND c.status='accepted'
      AND m.status='active' AND (m.expires_at IS NULL OR m.expires_at>?)"""
_WORKSPACE_FILTER = """ WHERE c.workspace_id=? AND c.status='accepted' AND m.kind='task_experience'
      AND m.status='active' AND (m.expires_at IS NULL OR m.expires_at>?)"""
_WORKSPACE_COLUMNS = """, c.workspace_sha256, (
    SELECT json_group_array(path) FROM (
        SELECT path FROM memory_candidate_files WHERE candidate_id=c.id ORDER BY ordinal
    )
) AS source_paths """


def context_matches(
    reader: SqlReader, scope: MemoryScope, workspace_sha256: str, now: datetime,
    query: str, match: str, limit: int,
) -> list[sqlite3.Row]:
    require_workspace(reader, scope)
    if not recall_allowed(reader, scope):
        return []
    return reader.execute(
        _PROJECTION + ", (m.title=? COLLATE NOCASE OR m.keywords=? COLLATE NOCASE) AS exact_match"
        + _ELIGIBLE + " JOIN memory_records_fts ON memory_records_fts.rowid=m.ordinal " + _FILTER
        + """ AND memory_records_fts MATCH ?
             ORDER BY exact_match DESC, m.created_at DESC, m.memory_id LIMIT ?""",
        (query, query, scope.id, workspace_sha256, timestamp(now), match, limit),
    ).fetchall()


def current_context_matches(
    reader: SqlReader, scope: MemoryScope, workspace_sha256: str, now: datetime, memory_ids: tuple[str, ...],
) -> list[sqlite3.Row]:
    require_workspace(reader, scope)
    if not recall_allowed(reader, scope):
        return []
    return reader.execute(
        _PROJECTION + _ELIGIBLE + _FILTER + " AND m.memory_id IN (SELECT value FROM json_each(?))",
        (scope.id, workspace_sha256, timestamp(now), json.dumps(list(memory_ids))),
    ).fetchall()


def workspace_experience_matches(
    reader: SqlReader, workspace_id: str, now: datetime,
    mode: Literal["exact", "keyword", "ranked"], query: str, terms: tuple[str, ...], limit: int,
) -> tuple[list[sqlite3.Row], WorkspaceBinding | None]:
    scope = MemoryScope("workspace", workspace_id)
    if not recall_allowed(reader, scope):
        return [], None
    exact = "(m.title=? COLLATE NOCASE OR m.keywords=? COLLATE NOCASE)"
    if mode == "exact":
        join, predicate = "", exact
        parameters: tuple[str, ...] = (query, query)
    else:
        join = " JOIN memory_records_fts ON memory_records_fts.rowid=m.ordinal "
        predicate = "memory_records_fts MATCH ?"
        match = "{title keywords} : (" + " OR ".join(f'"{term}"' for term in terms) + ")"
        parameters = (match,)
    rows = reader.execute(
        _PROJECTION + _WORKSPACE_COLUMNS + ", " + exact + " AS exact_match "
        + _ELIGIBLE + join + _WORKSPACE_FILTER + " AND " + predicate
        + """ AND EXISTS (SELECT 1 FROM memory_candidate_files WHERE candidate_id=c.id)
             ORDER BY exact_match DESC, m.created_at DESC, m.memory_id LIMIT ?""",
        (query, query, workspace_id, timestamp(now), *parameters, limit),
    ).fetchall()
    return rows, workspace_binding(reader, workspace_id) if rows else None


def workspace_experience_index(
    reader: SqlReader, scope: MemoryScope, now: datetime, limit: int,
) -> list[sqlite3.Row]:
    if not recall_allowed(reader, scope):
        return []
    return reader.execute(
        _PROJECTION + ", c.workspace_sha256 " + _ELIGIBLE + _WORKSPACE_FILTER
        + """ AND EXISTS (SELECT 1 FROM memory_candidate_files WHERE candidate_id=c.id)
             ORDER BY m.memory_id LIMIT ?""",
        (scope.id, timestamp(now), limit),
    ).fetchall()


def current_workspace_experiences(
    reader: SqlReader, workspace_id: str, now: datetime, memory_ids: tuple[str, ...], *, verify_files: bool,
) -> tuple[list[sqlite3.Row], WorkspaceBinding | None]:
    scope = MemoryScope("workspace", workspace_id)
    if not recall_allowed(reader, scope):
        return [], None
    rows = reader.execute(
        _PROJECTION + _WORKSPACE_COLUMNS + _ELIGIBLE + _WORKSPACE_FILTER
        + " AND m.memory_id IN (SELECT value FROM json_each(?))",
        (workspace_id, timestamp(now), json.dumps(list(memory_ids))),
    ).fetchall()
    return rows, workspace_binding(reader, workspace_id) if rows and verify_files else None
