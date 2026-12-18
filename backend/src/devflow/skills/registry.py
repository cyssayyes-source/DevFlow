"""Trusted management and runtime resolution for registered Skill roots."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal, cast

from devflow.application.skills.management import SkillSourceManagement
from devflow.application.skills.ports import SkillCatalogDiscovery
from devflow.application.skills.models import SkillSourceRegistration
from devflow.application.skills.ports import SkillSourceStore

from .loader import LocalSkillLoader, SkillWorkspaceFactory
from .models import SkillCatalog


@dataclass(frozen=True, slots=True)
class DiscoveredSkillSources:
    registrations: tuple[SkillSourceRegistration, ...]
    catalogs: tuple[SkillCatalog, ...]


class SkillSourceRegistry(SkillSourceManagement):
    """Root access begins with explicit registration and is identity-checked on use."""

    def __init__(self, store: SkillSourceStore, *, workspace_factory: SkillWorkspaceFactory) -> None:
        super().__init__(store, lambda path: workspace_factory(path).root_identity)
        self._workspace_factory = workspace_factory

    def _loader(self, registration: SkillSourceRegistration) -> LocalSkillLoader:
        self.require_root(registration)
        return LocalSkillLoader(
            registration.source_id, registration.root_path, registration.root_identity,
            workspace_factory=self._workspace_factory,
        )

    def discover_for(self, workspace_id: str) -> SkillCatalogDiscovery:
        registrations = self.store.enabled_for(workspace_id)
        catalogs: list[SkillCatalog] = []
        for registration in registrations:
            catalog = self._loader(registration).discover()
            catalogs.append(replace(catalog, config_version=registration.config_version,
                scope=cast(Literal["user", "workspace"], registration.scope),
                workspace_id=registration.workspace_id))
        return DiscoveredSkillSources(registrations, tuple(catalogs))

    def loader_for(self, source_id: str, *, workspace_id: str) -> LocalSkillLoader | None:
        for registration in self.store.enabled_for(workspace_id):
            if registration.source_id == source_id:
                return self._loader(registration)
        return None
