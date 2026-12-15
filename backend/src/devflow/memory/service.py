"""Explicit local memory commands and scope-filtered reads."""

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from uuid import uuid4

from devflow.infrastructure.sqlite import SqliteDatabase, request_digest
from devflow.memory.models import (
    MemoryAccess, MemoryDetails, MemoryKind, MemoryRecord, MemoryScope,
)
from devflow.application.memory import policy

from devflow.application.memory.policy import (
    MemoryConflict as MemoryConflict,
    MemoryIntentRequired as MemoryIntentRequired,
    MemoryNotFound as MemoryNotFound,
    MemoryOperationError as MemoryOperationError,
    MemoryScopeError as MemoryScopeError,
    SensitiveMemoryError as SensitiveMemoryError,
)
from devflow.infrastructure.sqlite.repositories import memory as records


class MemoryService:
    """Local use cases for trusted callers with pre-authorized scope grants.

    Bind per authenticated request or user action. Search returns user-asserted
    reference material. This service has no model or run-time consumer.
    """

    def __init__(
        self, database: SqliteDatabase, *, access: MemoryAccess, clock: Callable[[], datetime] = policy.utc_now,
        on_commit: Callable[[MemoryScope], None] | None = None,
    ) -> None:
        if not isinstance(access, MemoryAccess):
            raise TypeError("Memory requires authorized scope grants")
        self._database, self._access, self._clock = database, access, clock
        self._on_commit = on_commit

    def _authorize(self, scope: MemoryScope) -> None:
        policy.require_scope(self._access, scope)

    def save(
        self, *, scope: MemoryScope, kind: MemoryKind, details: MemoryDetails,
        idempotency_key: str, user_intent: bool = False,
    ) -> MemoryRecord:
        policy.require_intent(user_intent)
        self._authorize(scope)
        key = policy.receipt_key(idempotency_key)
        if kind not in policy.KINDS:
            raise ValueError("Unsupported memory kind")
        request = {"operation": "save", "scope": asdict(scope), "kind": kind, "details": policy.validated_details(details)}
        with self._database.transaction() as tx:
            records.require_workspace(tx, scope)
            receipt = tx.find_receipt(policy.receipt_scope(scope), key, request)
            if receipt is not None:
                return records.find_record(tx, scope, *policy.receipt_reference(receipt.response_body))
            now = policy.timestamp(self._clock())
            result = records.insert(
                tx, scope, "memory_" + uuid4().hex, 1, kind, details,
                now=now, source_digest=request_digest(request), validity_version=1,
            )
            tx.store_receipt(policy.receipt_scope(scope), key, request, 201,
                             {"memory_id": result.memory_id, "revision": result.revision}, now)
            tx.commit()
        policy.notify_commit(self._on_commit, scope)
        return result

    def revise(
        self, *, scope: MemoryScope, memory_id: str, expected_revision: int, details: MemoryDetails,
        idempotency_key: str, user_intent: bool = False,
    ) -> MemoryRecord:
        policy.require_intent(user_intent)
        self._authorize(scope)
        key = policy.receipt_key(idempotency_key)
        request = {
            "operation": "revise", "scope": asdict(scope), "memory_id": policy.identifier(memory_id),
            "expected_revision": policy.revision(expected_revision), "details": policy.validated_details(details),
        }
        with self._database.transaction() as tx:
            records.require_workspace(tx, scope)
            receipt = tx.find_receipt(policy.receipt_scope(scope), key, request)
            if receipt is not None:
                return records.find_record(tx, scope, *policy.receipt_reference(receipt.response_body))
            current = policy.require_active(records.find_record(tx, scope, memory_id, None), expected_revision)
            now = policy.timestamp(self._clock())
            records.retire(tx, current, "superseded", now)
            result = records.insert(
                tx, scope, memory_id, expected_revision + 1, current.kind, details,
                now=now, source_digest=request_digest(request), validity_version=current.validity_version + 1,
            )
            tx.store_receipt(policy.receipt_scope(scope), key, request, 200,
                             {"memory_id": result.memory_id, "revision": result.revision}, now)
            tx.commit()
        policy.notify_commit(self._on_commit, scope)
        return result

    def revoke(
        self, *, scope: MemoryScope, memory_id: str, expected_revision: int, user_intent: bool = False,
    ) -> None:
        policy.require_intent(user_intent)
        self._authorize(scope)
        policy.identifier(memory_id)
        policy.revision(expected_revision)
        with self._database.transaction() as tx:
            records.require_workspace(tx, scope)
            current = records.find_record(tx, scope, memory_id, None)
            if current.revision != expected_revision:
                raise MemoryConflict("Memory revision is no longer current")
            if current.status == "revoked":
                return
            records.retire(tx, current, "revoked", policy.timestamp(self._clock()))
            tx.commit()
        policy.notify_commit(self._on_commit, scope)

    def forget(self, *, scope: MemoryScope, memory_id: str, user_intent: bool = False) -> None:
        policy.require_intent(user_intent)
        self._authorize(scope)
        policy.identifier(memory_id)
        with self._database.transaction() as tx:
            records.require_workspace(tx, scope)
            if not records.forget_record(tx, scope, memory_id, policy.timestamp(self._clock())):
                return
            tx.commit()
        policy.notify_commit(self._on_commit, scope)

    def set_recall_enabled(
        self, *, scope: MemoryScope, enabled: bool, idempotency_key: str, user_intent: bool = False,
    ) -> None:
        policy.require_intent(user_intent)
        self._authorize(scope)
        key = policy.receipt_key(idempotency_key)
        if type(enabled) is not bool:
            raise ValueError("Expected a boolean recall setting")
        request = {"operation": "set_recall_enabled", "scope": asdict(scope), "enabled": enabled}
        with self._database.transaction() as tx:
            records.require_workspace(tx, scope)
            if tx.find_receipt(policy.receipt_scope(scope), key, request) is not None:
                return
            now = policy.timestamp(self._clock())
            records.set_recall(tx, scope, enabled, now)
            tx.store_receipt(policy.receipt_scope(scope), key, request, 204, {}, now)
            tx.commit()
        policy.notify_commit(self._on_commit, scope)

    def get(self, *, scope: MemoryScope, memory_id: str, revision: int | None = None) -> MemoryRecord:
        """Inspect a record, including retained inactive revisions."""
        self._authorize(scope)
        policy.identifier(memory_id)
        if revision is not None:
            policy.revision(revision)
        with self._database.snapshot() as reader:
            records.require_workspace(reader, scope)
            return records.find_record(reader, scope, memory_id, revision)

    def list(
        self, *, scope: MemoryScope, include_inactive: bool = False, limit: int = 100,
    ) -> tuple[MemoryRecord, ...]:
        self._authorize(scope)
        with self._database.snapshot() as reader:
            records.require_workspace(reader, scope)
            return records.list_records(reader, scope, include_inactive, policy.limit(limit))

    def search(self, *, scope: MemoryScope, query: str, limit: int = 20) -> tuple[MemoryRecord, ...]:
        """Return bounded active matches for an explicit search in one scope."""
        self._authorize(scope)
        limit = policy.limit(limit)
        match = policy.search_terms(query)
        with self._database.snapshot() as reader:
            records.require_workspace(reader, scope)
            if match is None or not records.recall_allowed(reader, scope):
                return ()
            return records.search(reader, scope, policy.timestamp(self._clock()), match, limit)


def verify_search_index(database: SqliteDatabase) -> None:
    with database.transaction() as tx:
        records.verify_search_index(tx)


def rebuild_search_index(database: SqliteDatabase) -> int:
    with database.transaction() as tx:
        count = records.rebuild_search_index(tx)
        tx.commit()
        return count
