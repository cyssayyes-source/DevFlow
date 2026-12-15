"""Bounded, opt-in source for the context consumer to review and revalidate."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256
import json
import re
import sqlite3
from typing import Literal

from devflow.infrastructure.sqlite import SqliteDatabase, request_digest
from devflow.application.memory.policy import require_workspace_scope, workspace_digest
from devflow.infrastructure.sqlite.repositories.memory_candidates import terminal_source
from devflow.memory.layers import LongTermMemoryReference
from devflow.memory.models import MemoryAccess, MemoryScope, TerminalMemorySource
from devflow.application.memory.policy import (
    MemoryConflict, MemoryScopeError, TERM as _TERM, search_terms as _search_terms,
    timestamp as _timestamp, utc_now as _utc_now,
)
from devflow.infrastructure.sqlite.repositories.memory import (
    SqlReader as _SqlReader, recall_allowed as _recall_allowed, require_workspace as _require_workspace,
)
from devflow.memory.workspace_version import WorkspaceMemoryVersions
from devflow.application.memory.models import WorkspaceBinding
from devflow.infrastructure.sqlite.repositories.workspace_memory import binding as workspace_binding
from devflow.context.ports import SourceVersion

_MAX_ITEMS = 10
_MAX_BYTES = 16 * 1024
_ELIGIBLE = """
    FROM memory_candidates c
    JOIN memory_records m ON m.scope_type='workspace' AND m.scope_id=c.workspace_id
        AND m.memory_id=c.memory_id AND m.revision=c.memory_revision
    JOIN memory_terminal_run_sources v ON v.workspace_id=c.workspace_id AND v.run_id=c.run_id
        AND v.event_seq=c.event_seq
"""
_FILTER = """
    WHERE c.workspace_id=? AND c.workspace_sha256=? AND c.status='accepted'
      AND m.status='active' AND (m.expires_at IS NULL OR m.expires_at>?)
"""
_PROJECTION = """
    SELECT v.*, c.event_sha256, m.memory_id, m.revision, m.validity_version, m.title, m.content,
           m.content_sha256, m.expires_at, m.applies_when
"""
_WORKSPACE_FILTER = """
    WHERE c.workspace_id=? AND c.status='accepted' AND m.kind='task_experience'
      AND m.status='active' AND (m.expires_at IS NULL OR m.expires_at>?)
"""
_WORKSPACE_COLUMNS = """, c.workspace_sha256, (
    SELECT json_group_array(path) FROM (
        SELECT path FROM memory_candidate_files WHERE candidate_id=c.id ORDER BY ordinal
    )
) AS source_paths """
_REFERENCE_ID = re.compile(r"memory_reference_([0-9a-f]{32})")
MAX_WORKSPACE_REFERENCES = 2


@dataclass(frozen=True, slots=True)
class MemoryCandidateContext:
    """A proposed read-only Context input with its authority and provenance."""

    memory_id: str
    revision: int
    validity_version: int
    scope: MemoryScope
    workspace_sha256: str
    title: str
    content: str
    applies_when: str
    content_sha256: str
    source: TerminalMemorySource
    expires_at: str | None
    selection_reason: Literal["exact", "fts_keyword"]
    kind: Literal["task_experience"] = "task_experience"
    evidence_class: Literal["user_asserted"] = "user_asserted"
    status: Literal["active"] = "active"
    trust_label: Literal["reference_only"] = "reference_only"

    def as_reference(self) -> LongTermMemoryReference:
        return LongTermMemoryReference(
            memory_id=self.memory_id, revision=self.revision, validity_version=self.validity_version,
            scope=self.scope, title=self.title, content=self.content, selection_reason=self.selection_reason,
            source_hash=self.source_version().sha256, evidence_class=self.evidence_class,
            trust_label=self.trust_label, expires_at=datetime.fromisoformat(self.expires_at) if self.expires_at else None,
        )

    def source_version(self) -> SourceVersion:
        """Return the source identity for the consumer's existing SourceGuard."""
        digest = request_digest({
            "workspace_sha256": self.workspace_sha256, "title": self.title, "content_sha256": self.content_sha256,
            "applies_when": self.applies_when, "source_sha256": self.source.sha256,
        })
        return SourceVersion(self.memory_id, self.scope.id, self.revision, self.validity_version,
                             digest, self.status, self.expires_at)

    def reference_version(self) -> SourceVersion:
        """Namespace storage IDs away from Run-owned messages and artifacts."""
        version = self.source_version()
        return SourceVersion("memory_reference_" + self.memory_id.removeprefix("memory_"),
                             version.workspace_id, version.version, version.validity_version,
                             version.sha256, version.status, version.expires_at)


def _item(
    row: sqlite3.Row, scope: MemoryScope, workspace_sha256: str,
    reason: Literal["exact", "fts_keyword"],
) -> MemoryCandidateContext | None:
    source = terminal_source(row)
    if (source.sha256 != row["event_sha256"]
            or sha256(row["content"].encode()).hexdigest() != row["content_sha256"]):
        return None
    return MemoryCandidateContext(
        row["memory_id"], row["revision"], row["validity_version"], scope, workspace_sha256,
        row["title"], row["content"], row["applies_when"], row["content_sha256"],
        source, row["expires_at"], reason,
    )


class MemoryContextSource:
    """Read only confirmed workspace experiences bound to current trusted workspace facts.

    The caller supplies the current workspace digest and must re-acquire it before
    validating selected items. The caller also owns Context budget and authority.
    """

    def __init__(
        self, database: SqliteDatabase, *, access: MemoryAccess, enabled: bool = False,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if type(enabled) is not bool:
            raise ValueError("Expected a boolean context recall setting")
        self._database, self._access, self._enabled, self._clock = database, access, enabled, clock

    def select(
        self, *, scope: MemoryScope, query: str, workspace_sha256: str, limit: int = 5, max_bytes: int = 4096,
    ) -> tuple[MemoryCandidateContext, ...]:
        if not self._enabled:
            return ()
        require_workspace_scope(self._access, scope)
        workspace_digest(workspace_sha256)
        if type(limit) is not int or not 1 <= limit <= _MAX_ITEMS:
            raise ValueError("Invalid context recall limit")
        if type(max_bytes) is not int or not 1 <= max_bytes <= _MAX_BYTES:
            raise ValueError("Invalid context recall byte budget")
        match = _search_terms(query)
        if match is None:
            return ()
        with self._database.snapshot() as reader:
            _require_workspace(reader, scope)
            if not _recall_allowed(reader, scope):
                return ()
            rows = reader.execute(
                _PROJECTION + ", (m.title=? COLLATE NOCASE OR m.keywords=? COLLATE NOCASE) AS exact_match"
                + _ELIGIBLE + " JOIN memory_records_fts ON memory_records_fts.rowid=m.ordinal "
                + _FILTER
                + """ AND memory_records_fts MATCH ?
                      ORDER BY exact_match DESC, m.created_at DESC, m.memory_id LIMIT ?""",
                (query, query, scope.id, workspace_sha256, _timestamp(self._clock()), match, _MAX_ITEMS),
            ).fetchall()
        selected = []
        for row in rows:
            item = _item(row, scope, workspace_sha256, "exact" if row["exact_match"] else "fts_keyword")
            if item is None:
                continue
            size = len(json.dumps(asdict(item), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if size <= max_bytes:
                selected.append(item)
                max_bytes -= size
                if len(selected) == limit:
                    break
        return tuple(selected)

    def validate(
        self, *, scope: MemoryScope, workspace_sha256: str, selected: tuple[MemoryCandidateContext, ...],
    ) -> bool:
        """Check the frozen sources in one snapshot before the consumer uses them."""
        if not selected:
            return True
        if not self._enabled or len(selected) > _MAX_ITEMS:
            return False
        require_workspace_scope(self._access, scope)
        workspace_digest(workspace_sha256)
        expected = {item.memory_id: item for item in selected}
        if len(expected) != len(selected) or any(item.scope != scope for item in selected):
            return False
        with self._database.snapshot() as reader:
            _require_workspace(reader, scope)
            if not _recall_allowed(reader, scope):
                return False
            rows = reader.execute(
                _PROJECTION + _ELIGIBLE + _FILTER
                + " AND m.memory_id IN (SELECT value FROM json_each(?))",
                (scope.id, workspace_sha256, _timestamp(self._clock()), json.dumps(list(expected))),
            ).fetchall()
        return len(rows) == len(expected) and all(
            _item(row, scope, workspace_sha256, expected[row["memory_id"]].selection_reason)
            == expected[row["memory_id"]]
            for row in rows
        )


class WorkspaceExperienceSource:
    """Read confirmed, file-bound experiences for the runtime's authorized Workspace."""

    def __init__(self, database: SqliteDatabase, versions: WorkspaceMemoryVersions) -> None:
        self.database, self._versions = database, versions

    @staticmethod
    def owns(source_id: str) -> bool:
        return _REFERENCE_ID.fullmatch(source_id) is not None

    def select(self, workspace_id: str, trigger: str, *, limit: int, now: datetime
               ) -> tuple[MemoryCandidateContext, ...]:
        return self.search(workspace_id, trigger, limit=limit, now=now, max_bytes=4096, mode="ranked")

    def search(self, workspace_id: str, trigger: str, *, limit: int, now: datetime,
               max_bytes: int, mode: Literal["exact", "keyword", "ranked"]) -> tuple[MemoryCandidateContext, ...]:
        if type(limit) is not int or not 1 <= limit <= MAX_WORKSPACE_REFERENCES:
            raise ValueError("Invalid workspace experience limit")
        if type(max_bytes) is not int or not 1 <= max_bytes <= _MAX_BYTES:
            raise ValueError("Invalid workspace experience byte budget")
        # Use only the accepted trigger, with whole terms from the front of the
        # task. Match titles/keywords so arbitrary prose in an old lesson does
        # not itself make the lesson relevant.
        query = trigger[:512].strip()
        terms = tuple(dict.fromkeys(term.lower() for term in _TERM.findall(query) if 3 <= len(term) <= 64))[:12]
        if not query or (not terms and mode != "exact"):
            return ()
        exact = "(m.title=? COLLATE NOCASE OR m.keywords=? COLLATE NOCASE)"
        parameters: tuple[str, ...]
        if mode == "exact":
            join, predicate = "", exact
            parameters = (query, query)
        else:
            join = " JOIN memory_records_fts ON memory_records_fts.rowid=m.ordinal "
            predicate = "memory_records_fts MATCH ?"
            match = "{title keywords} : (" + " OR ".join(f'"{term}"' for term in terms) + ")"
            parameters = (match,)
        scope = MemoryScope("workspace", workspace_id)
        with self.database.snapshot() as reader:
            if not _recall_allowed(reader, scope):
                return ()
            rows = reader.execute(
                _PROJECTION + _WORKSPACE_COLUMNS
                + ", " + exact + " AS exact_match "
                + _ELIGIBLE + join + _WORKSPACE_FILTER + " AND " + predicate
                + """ AND EXISTS (SELECT 1 FROM memory_candidate_files WHERE candidate_id=c.id)
                      ORDER BY exact_match DESC, m.created_at DESC, m.memory_id LIMIT ?""",
                (query, query, workspace_id, _timestamp(now), *parameters, _MAX_ITEMS),
            ).fetchall()
            binding = workspace_binding(reader, workspace_id) if rows else None
        if binding is None:
            return ()
        checked: dict[tuple[str, ...], str | None] = {}
        selected = []
        budget = min(max_bytes, 4096)
        for row in rows:
            reason: Literal["exact", "fts_keyword"] = (
                "exact" if mode != "keyword" and row["exact_match"] else "fts_keyword"
            )
            item = _item(row, scope, row["workspace_sha256"], reason)
            if item is None:
                continue
            size = len(json.dumps(asdict(item), ensure_ascii=False, separators=(",", ":")).encode())
            if size > budget:
                continue
            paths = tuple(json.loads(row["source_paths"]))
            if paths not in checked:
                # Limit file observations independently of the lexical scan.
                if len(checked) == MAX_WORKSPACE_REFERENCES:
                    continue
                checked[paths] = self._observe(binding, paths)
            if checked[paths] == item.workspace_sha256:
                selected.append(item)
                budget -= size
                if len(selected) == limit:
                    break
        return tuple(selected)

    def index_candidates(self, scope: MemoryScope, *, now: datetime, limit: int
                         ) -> tuple[MemoryCandidateContext, ...]:
        """Read one bounded generation for an already authorized workspace."""
        with self.database.snapshot() as reader:
            if not _recall_allowed(reader, scope):
                return ()
            rows = reader.execute(
                _PROJECTION + ", c.workspace_sha256 " + _ELIGIBLE + _WORKSPACE_FILTER
                + """ AND EXISTS (SELECT 1 FROM memory_candidate_files WHERE candidate_id=c.id)
                      ORDER BY m.memory_id LIMIT ?""",
                (scope.id, _timestamp(now), limit + 1),
            ).fetchall()
        if len(rows) > limit:
            raise MemoryConflict("Workspace exceeds experimental index capacity")
        return tuple(item for row in rows
                     if (item := _item(row, scope, row["workspace_sha256"], "fts_keyword")) is not None)

    def current(self, reader: _SqlReader, workspace_id: str, source_ids: tuple[str, ...], *,
                now: datetime, verify_files: bool = True) -> dict[str, MemoryCandidateContext]:
        """Reacquire only registered source identities in the caller's snapshot."""
        matches = tuple(_REFERENCE_ID.fullmatch(identifier) for identifier in source_ids)
        memory_ids = ["memory_" + match[1] for match in matches if match is not None]
        if len(memory_ids) != len(source_ids) or not 1 <= len(memory_ids) <= MAX_WORKSPACE_REFERENCES:
            return {}
        scope = MemoryScope("workspace", workspace_id)
        if not _recall_allowed(reader, scope):
            return {}
        rows = reader.execute(
            _PROJECTION + _WORKSPACE_COLUMNS + _ELIGIBLE + _WORKSPACE_FILTER
            + " AND m.memory_id IN (SELECT value FROM json_each(?))",
            (workspace_id, _timestamp(now), json.dumps(memory_ids)),
        ).fetchall()
        if len(rows) != len(memory_ids):
            return {}
        binding = workspace_binding(reader, workspace_id) if verify_files else None
        checked: dict[tuple[str, ...], str | None] = {}
        items = {}
        for row in rows:
            paths = tuple(json.loads(row["source_paths"]))
            item = _item(row, scope, row["workspace_sha256"], "fts_keyword")
            if not paths or item is None:
                return {}
            if binding is not None:
                if paths not in checked:
                    checked[paths] = self._observe(binding, paths)
                if checked[paths] != item.workspace_sha256:
                    return {}
            items[item.reference_version().source_id] = item
        return items

    def _observe(self, binding: WorkspaceBinding, paths: tuple[str, ...]) -> str | None:
        try:
            return self._versions.observe(binding, paths).sha256
        except (MemoryConflict, MemoryScopeError, ValueError):
            return None
