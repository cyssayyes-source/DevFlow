"""Trusted management and runtime resolution for registered Skill roots."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal, cast

from devflow.application.skills.models import SkillSourceRegistration
from devflow.application.skills.ports import SkillSourceStore
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.workspaces.models import WorkspaceError

from .loader import LocalSkillLoader
from .models import SkillCatalog


@dataclass(frozen=True, slots=True)
class DiscoveredSkillSources:
    registrations: tuple[SkillSourceRegistration, ...]
    catalogs: tuple[SkillCatalog, ...]


class SkillSourceRegistry:
    """Root access begins with explicit registration and is identity-checked on use."""

    def __init__(self, store: SkillSourceStore) -> None:
        self.store = store

    def register(self, *, source_id: str, scope: str, workspace_id: str | None,
                 root_path: str, created_at: str,
                 expected_version: int | None = None) -> SkillSourceRegistration:
        workspace = WindowsWorkspace(root_path)
        return self.store.register(source_id=source_id, scope=scope, workspace_id=workspace_id,
            root_path=root_path, root_identity=workspace.root_identity, created_at=created_at,
            expected_version=expected_version)

    def set_enabled(self, source_id: str, *, enabled: bool, expected_version: int,
                    updated_at: str) -> SkillSourceRegistration:
        return self.store.set_enabled(source_id, enabled=enabled, expected_version=expected_version,
                                      updated_at=updated_at)

    def discover_for(self, workspace_id: str) -> DiscoveredSkillSources:
        registrations = self.store.enabled_for(workspace_id)
        catalogs: list[SkillCatalog] = []
        for registration in registrations:
            workspace = WindowsWorkspace(registration.root_path)
            if workspace.root_identity != registration.root_identity:
                raise WorkspaceError("SKILL_ROOT_CHANGED", "Registered Skill root has changed.")
            catalog = LocalSkillLoader(registration.source_id, registration.root_path,
                registration.root_identity).discover()
            catalogs.append(replace(catalog, config_version=registration.config_version,
                scope=cast(Literal["user", "workspace"], registration.scope),
                workspace_id=registration.workspace_id))
        return DiscoveredSkillSources(registrations, tuple(catalogs))

    def loader_for(self, source_id: str, *, workspace_id: str) -> LocalSkillLoader | None:
        for registration in self.store.enabled_for(workspace_id):
            if registration.source_id == source_id:
                workspace = WindowsWorkspace(registration.root_path)
                if workspace.root_identity != registration.root_identity:
                    raise WorkspaceError("SKILL_ROOT_CHANGED", "Registered Skill root has changed.")
                return LocalSkillLoader(source_id, registration.root_path, registration.root_identity)
        return None

    def validate_snapshot(self, snapshot: SkillCatalog, *, workspace_id: str) -> None:
        registration = self.store.get(snapshot.source_id)
        if registration is None or not registration.enabled:
            raise WorkspaceError("SKILL_DISABLED", "A frozen Skill source is no longer enabled.")
        if ((registration.scope == "workspace" and registration.workspace_id != workspace_id)
                or registration.config_version != snapshot.config_version
                or registration.scope != snapshot.scope or registration.workspace_id != snapshot.workspace_id
                or registration.root_identity != snapshot.root_identity):
            raise WorkspaceError("SKILL_SOURCE_CHANGED", "A frozen Skill source configuration has changed.")
        if WindowsWorkspace(registration.root_path).root_identity != snapshot.root_identity:
            raise WorkspaceError("SKILL_ROOT_CHANGED", "Registered Skill root has changed.")
