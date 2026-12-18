"""Compatibility composition facade for Run creation intent application use cases."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict
from datetime import datetime, timezone
import sqlite3
from typing import Any, cast

from devflow.application.runs.creation_intent_service import (
    RunCreationIntentService as ApplicationRunCreationIntentService,
)
from devflow.application.runs.creation_intents import CreationResolution, RunCreationIntent
from devflow.application.common.credentials import ProviderBinding
from devflow.application.runs.create import PreparedRun
from devflow.application.runs.intent_documents import creation_document
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.run_creation_intent_store import SqliteRunCreationIntentStore
from devflow.runtime.owners import BackendOwner
from devflow.runtime.runs import RunService


class _RunServicePort:
    def __init__(self, runs: RunService) -> None:
        self._runs = runs

    def operation(self) -> AbstractContextManager[None]:
        return self._runs.operation()

    def require_ready(self) -> None:
        self._runs.require_ready()

    def prepare_profiled(
        self, session_id: str, request: dict[str, Any], *, profile: FrozenRunProfile,
    ) -> PreparedRun:
        return self._runs.prepare_profiled(session_id, request, profile=profile)

    def recheck(
        self, transaction: object, session_id: str, config: dict[str, Any], binding: ProviderBinding,
    ) -> None:
        self._runs.recheck(cast(SqliteUnitOfWork, transaction), session_id, config, binding)

    def selected_sources(self, transaction: object, session_id: str, request: dict[str, Any]) -> list[dict[str, Any]]:
        return self._runs.selected_sources(cast(SqliteUnitOfWork, transaction), session_id, request)

    def stage_creation(
        self, transaction: object, session_id: str, request: dict[str, Any], *, idempotency_key: str,
        prepared: PreparedRun, creation_intent_id: str, expected_sources: str,
    ) -> dict[str, Any]:
        return self._runs.stage_creation(
            cast(SqliteUnitOfWork, transaction), session_id, request, idempotency_key=idempotency_key,
            prepared=prepared, creation_intent_id=creation_intent_id, expected_sources=expected_sources,
        )


class _BackendOwnerPort:
    def __init__(self, owner: BackendOwner) -> None:
        self._owner = owner
        self.worker_id, self.instance_id = owner.worker_id, owner.instance_id
        self.backend_identity, self.storage_binding = asdict(owner.identity), owner.storage_binding

    def require_current(self, transaction: object) -> None:
        self._owner.require_current(cast(SqliteUnitOfWork, transaction))


class RunCreationIntentService:
    """Preserve the runtime constructor while delegating lifecycle policy to application."""

    def __init__(
        self,
        runs: RunService,
        profiles: TrustedRunProfiles,
        owner: BackendOwner,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        profile_loader: Callable[[], TrustedRunProfiles] | None = None,
    ) -> None:
        if (runs.database is not owner.database or runs.health is None
                or type(profiles) is not TrustedRunProfiles or not callable(clock)
                or profile_loader is not None and not callable(profile_loader)):
            raise ValueError("Creation intents require the original registered owner and shared health")
        self.runs, self.profiles, self.owner = runs, profiles, owner
        self.database, self.clock = owner.database, clock
        self._profile_loader = profile_loader
        self._store = SqliteRunCreationIntentStore(owner.database)
        self._service = ApplicationRunCreationIntentService(
            _RunServicePort(runs), profiles, _BackendOwnerPort(owner), self._store,
            clock=clock, profile_loader=profile_loader,
        )

    @property
    def profile_loader(self) -> Callable[[], TrustedRunProfiles] | None:
        return self._profile_loader

    def now(self) -> datetime:
        return self._service.now()

    @staticmethod
    def _identifier(value: str) -> None:
        ApplicationRunCreationIntentService._identifier(value)

    @staticmethod
    def _intent(row: sqlite3.Row) -> RunCreationIntent:
        return RunCreationIntent(row["id"], row["document_hash"], row["document"].encode("utf-8"))

    _document = staticmethod(creation_document)

    def load_verified(
        self, reader: SqliteUnitOfWork | sqlite3.Connection, intent_id: str, *,
        digest: str, confirmation_scope: str,
    ) -> tuple[sqlite3.Row, dict[str, Any]]:
        row, document = self._service.load_verified(
            self._store.adapt(reader), intent_id, digest=digest, confirmation_scope=confirmation_scope,
        )
        return cast(sqlite3.Row, row), document

    def verified_receipt(
        self, reader: SqliteUnitOfWork | sqlite3.Connection, row: sqlite3.Row, document: dict[str, Any],
    ) -> dict[str, Any]:
        return self._service.verified_receipt(self._store.adapt(reader), row, document)

    def require_original(self, transaction: SqliteUnitOfWork, row: sqlite3.Row) -> None:
        self._service.require_original(self._store.adapt(transaction), row)

    def require_unused(self, row: sqlite3.Row) -> None:
        self._service.require_unused(row)

    def _confirmed(
        self, reader: SqliteUnitOfWork | sqlite3.Connection, row: sqlite3.Row,
        document: dict[str, Any], confirmation_id: str,
    ) -> dict[str, Any]:
        return self._service.confirmed(self._store.adapt(reader), row, document, confirmation_id)

    def prepare(
        self, session_id: str, request: dict[str, Any], *, idempotency_key: str,
        confirmation_scope: str, ttl_seconds: int = 300,
    ) -> RunCreationIntent:
        return self._service.prepare(
            session_id, request, idempotency_key=idempotency_key,
            confirmation_scope=confirmation_scope, ttl_seconds=ttl_seconds,
        )

    def confirm(
        self, intent_id: str, *, digest: str, confirmation_scope: str, confirmation_id: str,
    ) -> dict[str, Any]:
        return self._service.confirm(
            intent_id, digest=digest, confirmation_scope=confirmation_scope, confirmation_id=confirmation_id,
        )

    def resolve(self, intent_id: str, *, digest: str, confirmation_scope: str) -> CreationResolution:
        return self._service.resolve(intent_id, digest=digest, confirmation_scope=confirmation_scope)

    def revoke(self, intent_id: str, *, digest: str, confirmation_scope: str) -> CreationResolution:
        return self._service.revoke(intent_id, digest=digest, confirmation_scope=confirmation_scope)
