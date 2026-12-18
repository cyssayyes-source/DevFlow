"""Capabilities for Skill registrations, frozen Run catalogs and live source checks."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from devflow.application.skills.models import SkillSourceRegistration
from devflow.skills.models import SkillCatalog
from devflow.workspaces.models import FileIdentity

if TYPE_CHECKING:
    from devflow.application.runs.graph import GraphIdentity
    from devflow.skills.loader import LocalSkillLoader
    from devflow.skills.run_catalog import RunSkillCatalog


class RunSkillSource(ABC):
    """Trusted Run-bound access to frozen metadata and current Skill sources."""

    @abstractmethod
    def load_run_skill_catalog(self, identity: GraphIdentity) -> RunSkillCatalog: ...

    @abstractmethod
    def current_skill_source(self, identity: GraphIdentity) -> Callable[[str], LocalSkillLoader | None]: ...


class SkillSourceStore(Protocol):
    def database_identity(self) -> object: ...
    def get(self, source_id: str) -> SkillSourceRegistration | None: ...

    def enabled_for(self, workspace_id: str) -> tuple[SkillSourceRegistration, ...]: ...

    def user_sources(self, *, include_disabled: bool = False) -> tuple[SkillSourceRegistration, ...]: ...

    def for_workspace(
        self, workspace_id: str, *, include_disabled: bool = False,
    ) -> tuple[SkillSourceRegistration, ...]: ...

    def register(
        self, *, source_id: str, scope: str, workspace_id: str | None, root_path: str,
        root_identity: FileIdentity, created_at: str, expected_version: int | None = None,
    ) -> SkillSourceRegistration: ...

    def set_enabled(
        self, source_id: str, *, enabled: bool, expected_version: int, updated_at: str,
    ) -> SkillSourceRegistration: ...


class SkillCatalogDiscovery(Protocol):
    @property
    def catalogs(self) -> tuple[SkillCatalog, ...]: ...


class SkillCatalogSource(Protocol):
    def uses_database(self, database: object) -> bool: ...
    def discover_for(self, workspace_id: str) -> SkillCatalogDiscovery: ...
    def validate_snapshot(self, snapshot: SkillCatalog, *, workspace_id: str) -> None: ...
    def loader_for(self, source_id: str, *, workspace_id: str) -> LocalSkillLoader | None: ...
