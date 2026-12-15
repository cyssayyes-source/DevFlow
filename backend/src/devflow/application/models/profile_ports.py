"""Profile registration, discovery and selection bindings."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Protocol

from devflow.application.common.health import HealthCapability
from devflow.application.models.profiles import (
    DesktopProfileProposal,
    DesktopProfileRecord,
    FrozenProfile,
    ProfileMutationReceipt,
)


class ProfileSelection(Protocol):
    @property
    def database(self) -> object: ...

    @property
    def profile_loader(self) -> Callable[[], object] | None: ...

    @property
    def runs(self) -> object: ...

    @property
    def owner(self) -> object: ...


class ProfileRegistry(Protocol):
    @property
    def database(self) -> object: ...

    @property
    def lease(self) -> object: ...

    @property
    def health(self) -> HealthCapability: ...

    @property
    def logical(self) -> bool: ...

    @property
    def compaction(self) -> bool: ...

    @property
    def uses_agent_catalog(self) -> bool: ...

    def snapshot(self) -> object: ...

    def source(self) -> AbstractContextManager[None]: ...

    def register(self, proposal: DesktopProfileProposal, *, idempotency_key: str) -> ProfileMutationReceipt: ...

    def resolve_register(
        self, proposal: DesktopProfileProposal, *, idempotency_key: str
    ) -> ProfileMutationReceipt | None: ...

    def revoke(self, config_id: str, *, expected_version: int, idempotency_key: str) -> ProfileMutationReceipt: ...

    def resolve_revoke(
        self, config_id: str, *, expected_version: int, idempotency_key: str
    ) -> ProfileMutationReceipt | None: ...

    def get(self, config_id: str, *, version: int | None = None) -> DesktopProfileRecord[FrozenProfile] | None: ...

    def list_current(self, *, after: str = "", limit: int = 50) -> tuple[DesktopProfileRecord[FrozenProfile], ...]: ...

    def history(
        self, config_id: str, *, after_version: int = 0, limit: int = 50
    ) -> tuple[DesktopProfileRecord[FrozenProfile], ...]: ...
