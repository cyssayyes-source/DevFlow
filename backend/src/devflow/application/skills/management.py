"""Application operations for explicitly selected skill sources."""

from collections.abc import Callable

from devflow.application.skills.models import SkillSourceRegistration
from devflow.application.skills.ports import SkillSourceStore
from devflow.skills.models import SkillCatalog
from devflow.workspaces.models import FileIdentity, WorkspaceError


class SkillSourceManagement:
    def __init__(self, store: SkillSourceStore, identify_root: Callable[[str], FileIdentity]) -> None:
        self.store = store
        self._identify_root = identify_root

    def uses_database(self, database: object) -> bool:
        return database is not None and getattr(self.store, "database", None) is database

    def list_sources(
        self, workspace_id: str | None, *, include_disabled: bool,
    ) -> tuple[SkillSourceRegistration, ...]:
        if workspace_id is None:
            return self.store.user_sources(include_disabled=include_disabled)
        return self.store.for_workspace(workspace_id, include_disabled=include_disabled)

    def register(self, *, source_id: str, scope: str, workspace_id: str | None,
                 root_path: str, created_at: str,
                 expected_version: int | None = None) -> SkillSourceRegistration:
        identity = self._identify_root(root_path)
        return self.store.register(source_id=source_id, scope=scope, workspace_id=workspace_id,
            root_path=root_path, root_identity=identity, created_at=created_at,
            expected_version=expected_version)

    def set_enabled(self, source_id: str, *, enabled: bool, expected_version: int,
                    updated_at: str) -> SkillSourceRegistration:
        return self.store.set_enabled(source_id, enabled=enabled, expected_version=expected_version,
                                      updated_at=updated_at)

    def validate_snapshot(self, snapshot: SkillCatalog, *, workspace_id: str) -> None:
        registration = self.store.get(snapshot.source_id)
        if registration is None or not registration.enabled:
            raise WorkspaceError("SKILL_DISABLED", "A frozen Skill source is no longer enabled.")
        if ((registration.scope == "workspace" and registration.workspace_id != workspace_id)
                or registration.config_version != snapshot.config_version
                or registration.scope != snapshot.scope or registration.workspace_id != snapshot.workspace_id
                or registration.root_identity != snapshot.root_identity):
            raise WorkspaceError("SKILL_SOURCE_CHANGED", "A frozen Skill source configuration has changed.")
        self.require_root(registration)

    def require_root(self, registration: SkillSourceRegistration) -> None:
        if self._identify_root(registration.root_path) != registration.root_identity:
            raise WorkspaceError("SKILL_ROOT_CHANGED", "Registered Skill root has changed.")
