"""Immutable identity and registration values for local Skill sources."""

from dataclasses import dataclass

from devflow.workspaces.models import FileIdentity


@dataclass(frozen=True, slots=True)
class SkillSourceRegistration:
    source_id: str
    scope: str
    workspace_id: str | None
    root_path: str
    root_identity: FileIdentity
    enabled: bool
    config_version: int
