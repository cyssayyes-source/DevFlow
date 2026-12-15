"""User-triggered review of draft experiences grounded in durable Run outcomes."""

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from typing import Literal
from uuid import uuid4

from devflow.infrastructure.sqlite import SqliteDatabase, request_digest
from devflow.infrastructure.sqlite.database import SqliteUnitOfWork
from devflow.memory.models import (
    MemoryAccess, MemoryCandidate, MemoryDetails, MemoryRecord, MemoryScope, TerminalMemorySource,
)
from devflow.application.memory import policy
from devflow.application.memory.policy import MemoryConflict
from devflow.infrastructure.sqlite.repositories import memory as records
from devflow.infrastructure.sqlite.repositories.memory import SqlReader
from devflow.memory.workspace_version import WorkspaceVersion
from devflow.infrastructure.sqlite.repositories.workspace_memory import binding as workspace_binding
from devflow.infrastructure.sqlite.repositories import memory_candidates as candidates

ReviewAction = Literal["accept", "replace", "keep_both", "keep_existing", "forget_both", "reject"]
_REVIEW_ACTIONS = {
    "add": frozenset(("accept", "reject")),
    "duplicate": frozenset(("keep_existing", "forget_both", "reject")),
    "conflict": frozenset(("replace", "keep_both", "keep_existing", "forget_both", "reject")),
}
_POLICY_VERSION = 1
SAVING_ACTIONS = frozenset(("accept", "replace", "keep_both"))


def _require_current(reader: SqlReader, scope: MemoryScope, version: WorkspaceVersion, sha256: str) -> None:
    if version.sha256 != sha256 or workspace_binding(reader, scope.id) != version.binding:
        raise MemoryConflict("Workspace version has changed")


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
        policy.require_workspace_scope(self._access, scope)
        policy.identifier(run_id)
        policy.workspace_digest(workspace_sha256)
        payload = policy.validated_details(details)
        with self._database.transaction() as tx:
            source = candidates.terminal(tx, scope.id, run_id)
            proposal_sha256 = request_digest({
                "source": asdict(source), "workspace_sha256": workspace_sha256, "details": payload,
            })
            prior = candidates.proposal(tx, scope, run_id, _POLICY_VERSION)
            if prior is not None:
                if prior[0] != proposal_sha256:
                    raise MemoryConflict("A different proposal already exists for this Run")
                return prior[1]
            if version is not None:
                _require_current(tx, scope, version, workspace_sha256)
            review, related = candidates.related(tx, scope, details)
            result = candidates.insert(
                tx, candidate_id="candidate_" + uuid4().hex, scope=scope, source=source,
                workspace_sha256=workspace_sha256, version=_POLICY_VERSION, proposal_sha256=proposal_sha256,
                details=details, related=related, review=review, now=policy.timestamp(self._clock()),
                source_paths=() if version is None else version.paths,
            )
            tx.commit()
            return result

    def list_pending(self, *, scope: MemoryScope, limit: int = 20) -> tuple[MemoryCandidate, ...]:
        policy.require_workspace_scope(self._access, scope)
        with self._database.snapshot() as reader:
            records.require_workspace(reader, scope)
            return candidates.list_pending(reader, scope, policy.limit(limit))

    def terminal_for(self, *, scope: MemoryScope, run_id: str) -> TerminalMemorySource:
        policy.require_workspace_scope(self._access, scope)
        with self._database.snapshot() as reader:
            return candidates.terminal(reader, scope.id, policy.identifier(run_id))

    def pending_paths(self, *, scope: MemoryScope, candidate_id: str) -> tuple[str, ...] | None:
        policy.require_workspace_scope(self._access, scope)
        with self._database.snapshot() as reader:
            return candidates.pending_paths(reader, scope, policy.identifier(candidate_id))

    def origin_for(
        self, *, scope: MemoryScope, memory_id: str, revision: int,
    ) -> TerminalMemorySource | None:
        """Inspect the historical provenance of a retained revision."""
        policy.require_workspace_scope(self._access, scope)
        policy.identifier(memory_id)
        with self._database.snapshot() as reader:
            records.require_workspace(reader, scope)
            return candidates.origin(reader, scope, memory_id, policy.revision(revision))

    def review(
        self, *, scope: MemoryScope, candidate_id: str, action: ReviewAction, idempotency_key: str,
        edited: MemoryDetails | None = None, user_intent: bool = False, version: WorkspaceVersion | None = None,
    ) -> MemoryRecord | None:
        policy.require_intent(user_intent)
        policy.require_workspace_scope(self._access, scope)
        policy.identifier(candidate_id)
        key = policy.receipt_key(idempotency_key)
        request = {
            "operation": "review_candidate", "candidate_id": candidate_id, "action": action,
            "edited": None if edited is None else policy.validated_details(edited),
        }
        with self._database.transaction() as tx:
            writer = records.SqliteMemoryWriter(tx)
            writer.require_workspace(scope)
            prior = tx.find_receipt(policy.receipt_scope(scope), key, request)
            if prior is not None:
                return None if prior.response_status == 204 else writer.find_record(
                    scope, *policy.receipt_reference(prior.response_body),
                )
            candidate = candidates.get(tx, scope, candidate_id)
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
            result = self._review(tx, writer, candidate, candidate.details, action, edited, now)
            body = {} if result is None else {"memory_id": result.memory_id, "revision": result.revision}
            tx.store_receipt(policy.receipt_scope(scope), key, request, 204 if result is None else 200, body, now)
            tx.commit()
        if result is not None or action == "forget_both":
            policy.notify_commit(self._on_commit, scope)
        return result

    @staticmethod
    def _review(
        tx: SqliteUnitOfWork, writer: records.SqliteMemoryWriter, candidate: MemoryCandidate, original: MemoryDetails,
        action: ReviewAction, edited: MemoryDetails | None, now: str,
    ) -> MemoryRecord | None:
        if action == "reject":
            candidates.finish(tx, candidate, "revoked", None)
            return None
        scope = candidate.scope
        if candidates.related(tx, scope, original) != (candidate.review, candidate.related):
            raise MemoryConflict("Related memory changed after proposal")
        if action == "keep_existing":
            candidates.finish(tx, candidate, "revoked", None)
            return None
        if action == "forget_both":
            assert candidate.related is not None
            candidates.finish(tx, candidate, "revoked", None)
            writer.forget_record(scope, candidate.related[0], now)
            return None
        if candidates.terminal(tx, scope.id, candidate.source.run_id) != candidate.source:
            raise MemoryConflict("The terminal source has changed")
        details = edited or original
        if edited is not None:
            edited_review, edited_related = candidates.related(tx, scope, edited)
            if edited_review == "duplicate" or edited_related not in (None, candidate.related):
                raise MemoryConflict("The edited proposal overlaps a memory outside this review")
        memory_id, revision, validity = "memory_" + uuid4().hex, 1, 1
        if action == "replace":
            assert candidate.related is not None
            memory_id, expected_revision = candidate.related
            current = policy.require_active(writer.find_record(scope, memory_id, None), expected_revision)
            writer.retire(current, "superseded", now)
            revision, validity = current.revision + 1, current.validity_version + 1
        result = writer.insert(
            scope, memory_id, revision, "task_experience", details, now=now, validity_version=validity,
            source_digest=request_digest({"candidate_id": candidate.id, "source_sha256": candidate.source.sha256,
                                          "action": action, "details": policy.validated_details(details)}),
        )
        candidates.finish(tx, candidate, "accepted", result)
        return result
