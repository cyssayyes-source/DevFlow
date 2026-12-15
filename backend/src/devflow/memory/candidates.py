"""User-triggered review of draft experiences grounded in durable Run outcomes."""

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
import json
import re
import sqlite3
from typing import Literal
from uuid import uuid4

from devflow.infrastructure.sqlite import SqliteDatabase, request_digest
from devflow.infrastructure.sqlite.database import SqliteUnitOfWork
from devflow.memory.models import (
    MemoryAccess, MemoryCandidate, MemoryDetails, MemoryRecord, MemoryScope, TerminalMemorySource,
)
from devflow.application.memory import policy
from devflow.application.memory.policy import MemoryConflict, MemoryNotFound, MemoryScopeError
from devflow.infrastructure.sqlite.repositories import memory as records
from devflow.infrastructure.sqlite.repositories.memory import SqlReader
from devflow.memory.workspace_version import WorkspaceVersion, workspace_binding
from devflow.application.common.errors import StorageError

ReviewAction = Literal["accept", "replace", "keep_both", "keep_existing", "forget_both", "reject"]
_REVIEW_ACTIONS = {
    "add": frozenset(("accept", "reject")),
    "duplicate": frozenset(("keep_existing", "forget_both", "reject")),
    "conflict": frozenset(("replace", "keep_both", "keep_existing", "forget_both", "reject")),
}
_SHA256 = re.compile(r"[0-9a-f]{64}")
_POLICY_VERSION = 1
SAVING_ACTIONS = frozenset(("accept", "replace", "keep_both"))
_CANDIDATES = """SELECT c.*, (
    SELECT json_group_array(path) FROM (
        SELECT path FROM memory_candidate_files WHERE candidate_id=c.id ORDER BY ordinal
    )
) AS source_paths FROM memory_candidates c """


def workspace_digest(value: str) -> str:
    if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
        raise ValueError("A current workspace version digest is required")
    return value


def terminal_source(row: sqlite3.Row) -> TerminalMemorySource:
    facts = [row[field] for field in (
        "workspace_id", "run_id", "event_seq", "event_version", "run_status", "validation_status",
        "finished_at", "result_message_id", "result_version", "result_sha256",
    )]
    return TerminalMemorySource(
        run_id=row["run_id"], event_seq=row["event_seq"], event_version=row["event_version"],
        run_status=row["run_status"], validation_status=row["validation_status"], finished_at=row["finished_at"],
        result_message_id=row["result_message_id"], result_version=row["result_version"],
        result_sha256=row["result_sha256"], sha256=request_digest(facts),
    )


def _workspace_scope(access: MemoryAccess, scope: MemoryScope) -> None:
    policy.require_scope(access, scope)
    if scope.type != "workspace":
        raise MemoryScopeError("Run candidates require a workspace grant")


def _terminal(reader: SqlReader, workspace_id: str, run_id: str) -> TerminalMemorySource:
    row = reader.execute(
        """SELECT * FROM memory_terminal_run_sources WHERE workspace_id=? AND run_id=?
           ORDER BY event_seq DESC LIMIT 1""",
        (workspace_id, run_id),
    ).fetchone()
    if row is None:
        raise MemoryNotFound("A durable terminal outcome is unavailable in this workspace")
    return terminal_source(row)


def _details(row: sqlite3.Row) -> MemoryDetails:
    expires_at = row["expires_at"]
    return MemoryDetails(row["title"], row["content"], row["keywords"], row["applies_when"],
                         None if expires_at is None else datetime.fromisoformat(expires_at))


def _candidate(row: sqlite3.Row, source_paths: tuple[str, ...] = ()) -> MemoryCandidate:
    pending = row["status"] == "candidate"
    related = None if row["related_id"] is None else (row["related_id"], row["related_revision"])
    return MemoryCandidate(
        id=row["id"], scope=MemoryScope("workspace", row["workspace_id"]), details=_details(row) if pending else None,
        source=TerminalMemorySource(
            row["run_id"], row["event_seq"], row["event_version"], row["run_status"],
            row["validation_status"], row["finished_at"], row["result_message_id"], row["result_version"],
            row["result_sha256"], row["event_sha256"],
        ),
        workspace_sha256=row["workspace_sha256"], status=row["status"],
        review=row["review_kind"] if pending else "closed", related=related,
        created_at=datetime.fromisoformat(row["created_at"]),
        source_paths=source_paths,
    )


def _published_candidate(row: sqlite3.Row) -> MemoryCandidate:
    return _candidate(row, tuple(json.loads(row["source_paths"])))


def _require_current(reader: SqlReader, scope: MemoryScope, version: WorkspaceVersion, sha256: str) -> None:
    if version.sha256 != sha256 or workspace_binding(reader, scope.id) != version.binding:
        raise MemoryConflict("Workspace version has changed")


def _related(
    reader: SqlReader, scope: MemoryScope, details: MemoryDetails,
) -> tuple[Literal["add", "duplicate", "conflict"], tuple[str, int] | None]:
    expiry = None if details.expires_at is None else policy.timestamp(details.expires_at)
    row = reader.execute(
        """SELECT memory_id, revision,
                  (title=? AND content=? AND keywords=? AND applies_when=? AND expires_at IS ?) AS identical
           FROM memory_records
           WHERE scope_type=? AND scope_id=? AND kind='task_experience' AND status='active'
             AND title=? COLLATE NOCASE
           ORDER BY identical DESC, memory_id LIMIT 1""",
        (details.title, details.content, details.keywords, details.applies_when, expiry,
         scope.type, scope.id, details.title),
    ).fetchone()
    if row is None:
        return "add", None
    return ("duplicate" if row["identical"] else "conflict"), (row["memory_id"], row["revision"])


def _finish(
    tx: SqliteUnitOfWork, candidate: MemoryCandidate, status: Literal["accepted", "revoked"],
    result: MemoryRecord | None,
) -> None:
    tx.execute(
        """UPDATE memory_candidates
           SET status=?, title=NULL, content=NULL, keywords=NULL, applies_when=NULL, expires_at=NULL,
               memory_id=?, memory_revision=?
           WHERE workspace_id=? AND id=? AND status='candidate'""",
        (status, None if result is None else result.memory_id, None if result is None else result.revision,
         candidate.scope.id, candidate.id),
    )


class MemoryCandidateService:
    """Local review entry point, called after the user selects a terminal Run."""

    def __init__(
        self, database: SqliteDatabase, *, access: MemoryAccess, clock: Callable[[], datetime] = policy.utc_now,
        on_commit: Callable[[MemoryScope], None] | None = None,
    ) -> None:
        self._database, self._access, self._clock = database, access, clock
        self._on_commit = on_commit

    def propose_from_run(
        self, *, scope: MemoryScope, run_id: str, details: MemoryDetails, workspace_sha256: str,
        user_intent: bool = False, version: WorkspaceVersion | None = None,
    ) -> MemoryCandidate:
        policy.require_intent(user_intent)
        _workspace_scope(self._access, scope)
        policy.identifier(run_id)
        workspace_digest(workspace_sha256)
        payload = policy.validated_details(details)
        with self._database.transaction() as tx:
            source = _terminal(tx, scope.id, run_id)
            proposal_sha256 = request_digest({
                "source": asdict(source), "workspace_sha256": workspace_sha256, "details": payload,
            })
            prior = tx.execute(
                _CANDIDATES + "WHERE c.workspace_id=? AND c.run_id=? AND c.policy_version=?",
                (scope.id, run_id, _POLICY_VERSION),
            ).fetchone()
            if prior is not None:
                if prior["proposal_sha256"] != proposal_sha256:
                    raise MemoryConflict("A different proposal already exists for this Run")
                return _published_candidate(prior)
            if version is not None:
                _require_current(tx, scope, version, workspace_sha256)
            review, related = _related(tx, scope, details)
            row = tx.execute(
                """INSERT INTO memory_candidates (
                       id, workspace_id, run_id, event_seq, event_version, run_status, validation_status,
                       finished_at, result_message_id, result_version, result_sha256,
                       event_sha256, workspace_sha256, policy_version, proposal_sha256,
                       title, content, keywords, applies_when, expires_at, related_id, related_revision,
                       review_kind, status, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'candidate',?) RETURNING *""",
                ("candidate_" + uuid4().hex, scope.id, run_id, source.event_seq, source.event_version,
                 source.run_status, source.validation_status, source.finished_at, source.result_message_id,
                 source.result_version, source.result_sha256, source.sha256,
                 workspace_sha256, _POLICY_VERSION, proposal_sha256, details.title, details.content,
                 details.keywords, details.applies_when, payload["expires_at"], *(related or (None, None)),
                 review, policy.timestamp(self._clock())),
            ).fetchone()
            if row is None:
                raise StorageError("Memory candidate write did not return its record")
            source_paths = () if version is None else version.paths
            for ordinal, path in enumerate(source_paths):
                tx.execute("INSERT INTO memory_candidate_files VALUES (?, ?, ?)", (row["id"], ordinal, path))
            result = _candidate(row, source_paths)
            tx.commit()
            return result

    def list_pending(self, *, scope: MemoryScope, limit: int = 20) -> tuple[MemoryCandidate, ...]:
        _workspace_scope(self._access, scope)
        with self._database.snapshot() as reader:
            records.require_workspace(reader, scope)
            rows = reader.execute(
                _CANDIDATES + "WHERE c.workspace_id=? AND c.status='candidate' ORDER BY c.created_at, c.id LIMIT ?",
                (scope.id, policy.limit(limit)),
            ).fetchall()
        return tuple(_published_candidate(row) for row in rows)

    def terminal_for(self, *, scope: MemoryScope, run_id: str) -> TerminalMemorySource:
        _workspace_scope(self._access, scope)
        with self._database.snapshot() as reader:
            return _terminal(reader, scope.id, policy.identifier(run_id))

    def pending_paths(self, *, scope: MemoryScope, candidate_id: str) -> tuple[str, ...] | None:
        _workspace_scope(self._access, scope)
        with self._database.snapshot() as reader:
            row = reader.execute(
                _CANDIDATES + "WHERE c.workspace_id=? AND c.id=? AND c.status='candidate'",
                (scope.id, policy.identifier(candidate_id)),
            ).fetchone()
        return None if row is None else tuple(json.loads(row["source_paths"]))

    def origin_for(
        self, *, scope: MemoryScope, memory_id: str, revision: int,
    ) -> TerminalMemorySource | None:
        """Inspect the historical provenance of a retained revision."""
        _workspace_scope(self._access, scope)
        policy.identifier(memory_id)
        with self._database.snapshot() as reader:
            records.require_workspace(reader, scope)
            row = reader.execute(
                """SELECT c.* FROM memory_candidates c JOIN memory_records m
                     ON m.scope_type='workspace' AND m.scope_id=c.workspace_id
                     AND m.memory_id=c.memory_id AND m.revision=c.memory_revision
                   WHERE c.workspace_id=? AND c.memory_id=? AND c.memory_revision=?""",
                (scope.id, memory_id, policy.revision(revision)),
            ).fetchone()
        return None if row is None else _candidate(row).source

    def review(
        self, *, scope: MemoryScope, candidate_id: str, action: ReviewAction, idempotency_key: str,
        edited: MemoryDetails | None = None, user_intent: bool = False, version: WorkspaceVersion | None = None,
    ) -> MemoryRecord | None:
        policy.require_intent(user_intent)
        _workspace_scope(self._access, scope)
        policy.identifier(candidate_id)
        key = policy.receipt_key(idempotency_key)
        request = {
            "operation": "review_candidate", "candidate_id": candidate_id, "action": action,
            "edited": None if edited is None else policy.validated_details(edited),
        }
        with self._database.transaction() as tx:
            records.require_workspace(tx, scope)
            prior = tx.find_receipt(policy.receipt_scope(scope), key, request)
            if prior is not None:
                return None if prior.response_status == 204 else records.find_record(
                    tx, scope, *policy.receipt_reference(prior.response_body),
                )
            row = tx.execute(
                _CANDIDATES + "WHERE c.workspace_id=? AND c.id=?", (scope.id, candidate_id),
            ).fetchone()
            if row is None:
                raise MemoryNotFound("Candidate is unavailable in this workspace")
            candidate = _published_candidate(row)
            if candidate.details is None:
                raise MemoryConflict("Candidate was already reviewed")
            if action not in _REVIEW_ACTIONS[candidate.review]:
                raise MemoryConflict("Review action does not match the candidate")
            if edited is not None and action not in SAVING_ACTIONS:
                raise MemoryConflict("Only a saved revision can carry edited details")
            if action in SAVING_ACTIONS and candidate.source_paths:
                if version is None or version.paths != candidate.source_paths:
                    raise MemoryConflict("The candidate's workspace files must be reverified")
                _require_current(tx, scope, version, candidate.workspace_sha256)
            now = policy.timestamp(self._clock())
            result = self._review(tx, candidate, candidate.details, action, edited, now)
            body = {} if result is None else {"memory_id": result.memory_id, "revision": result.revision}
            tx.store_receipt(policy.receipt_scope(scope), key, request, 204 if result is None else 200, body, now)
            tx.commit()
        if result is not None or action == "forget_both":
            policy.notify_commit(self._on_commit, scope)
        return result

    @staticmethod
    def _review(
        tx: SqliteUnitOfWork, candidate: MemoryCandidate, original: MemoryDetails,
        action: ReviewAction, edited: MemoryDetails | None, now: str,
    ) -> MemoryRecord | None:
        if action == "reject":
            _finish(tx, candidate, "revoked", None)
            return None
        scope = candidate.scope
        if _related(tx, scope, original) != (candidate.review, candidate.related):
            raise MemoryConflict("Related memory changed after proposal")
        if action == "keep_existing":
            _finish(tx, candidate, "revoked", None)
            return None
        if action == "forget_both":
            assert candidate.related is not None
            _finish(tx, candidate, "revoked", None)
            records.forget_record(tx, scope, candidate.related[0], now)
            return None
        if _terminal(tx, scope.id, candidate.source.run_id) != candidate.source:
            raise MemoryConflict("The terminal source has changed")
        details = edited or original
        if edited is not None:
            edited_review, edited_related = _related(tx, scope, edited)
            if edited_review == "duplicate" or edited_related not in (None, candidate.related):
                raise MemoryConflict("The edited proposal overlaps a memory outside this review")
        memory_id, revision, validity = "memory_" + uuid4().hex, 1, 1
        if action == "replace":
            assert candidate.related is not None
            memory_id, expected_revision = candidate.related
            current = policy.require_active(records.find_record(tx, scope, memory_id, None), expected_revision)
            records.retire(tx, current, "superseded", now)
            revision, validity = current.revision + 1, current.validity_version + 1
        result = records.insert(
            tx, scope, memory_id, revision, "task_experience", details, now=now, validity_version=validity,
            source_digest=request_digest({"candidate_id": candidate.id, "source_sha256": candidate.source.sha256,
                                          "action": action, "details": policy.validated_details(details)}),
        )
        _finish(tx, candidate, "accepted", result)
        return result
