"""Immutable values returned by the bounded local Skill loader."""

from dataclasses import dataclass
import re
from typing import Literal

from devflow.runtime.ports.workspace import FileIdentity


SkillStatus = Literal["available", "invalid", "unsupported"]


@dataclass(frozen=True, slots=True)
class SkillDescriptor:
    source_id: str
    skill_id: str
    package_path: str
    name: str
    description: str
    definition_hash: str
    status: SkillStatus
    diagnostic: str | None = None

    def __post_init__(self) -> None:
        if (not isinstance(self.source_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", self.source_id) is None
                or not isinstance(self.name, str) or not 1 <= len(self.name) <= 255
                or not isinstance(self.package_path, str) or not 1 <= len(self.package_path) <= 255
                or not isinstance(self.skill_id, str) or len(self.skill_id) > 320
                or self.skill_id != f"{self.source_id}:{self.name}"
                or not isinstance(self.description, str) or len(self.description) > 1024
                or not isinstance(self.definition_hash, str) or len(self.definition_hash) > 64
                or self.status not in {"available", "invalid", "unsupported"}
                or self.diagnostic is not None and (not isinstance(self.diagnostic, str)
                    or len(self.diagnostic) > 512)
                or self.status == "available" and (
                    re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?", self.name) is None
                    or re.fullmatch(r"[0-9a-f]{64}", self.definition_hash) is None)):
            raise ValueError("Invalid Skill descriptor")


@dataclass(frozen=True, slots=True)
class SkillCatalog:
    source_id: str
    root_identity: FileIdentity
    descriptors: tuple[SkillDescriptor, ...]
    truncated: bool
    config_version: int = 1
    scope: Literal["user", "workspace"] = "user"
    workspace_id: str | None = None

    def __post_init__(self) -> None:
        if (not self.source_id or type(self.root_identity) is not FileIdentity
                or type(self.descriptors) is not tuple or any(type(item) is not SkillDescriptor for item in self.descriptors)
                or type(self.truncated) is not bool
                or type(self.config_version) is not int or self.config_version < 1
                or self.scope not in {"user", "workspace"}
                or (self.scope == "user" and self.workspace_id is not None)
                or (self.scope == "workspace" and (not isinstance(self.workspace_id, str)
                    or not self.workspace_id))):
            raise ValueError("Invalid frozen Skill source catalog")


@dataclass(frozen=True, slots=True)
class LoadedSkill:
    descriptor: SkillDescriptor
    content_hash: str
    content: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class LoadedSkillResource:
    descriptor: SkillDescriptor
    path: str
    content_hash: str
    content: str
    size_bytes: int
    start_line: int
    end_line: int
    truncated: bool
