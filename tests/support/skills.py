"""Explicit skill source composition for runtime fixtures."""

from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.infrastructure.skills import SkillSourceStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.skills.registry import SkillSourceRegistry


def skill_registry(database: SqliteDatabase) -> SkillSourceRegistry:
    return SkillSourceRegistry(SkillSourceStore(database), workspace_factory=WindowsWorkspace)
