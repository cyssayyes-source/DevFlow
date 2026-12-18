"""Read registered local Skill packages through rooted Windows file handles."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import time
from pathlib import Path
from typing import Any, Protocol, cast

import yaml

from devflow.workspaces.policy import validate_relative_path
from devflow.workspaces.models import FileIdentity, WorkspaceError, WorkspaceReader

from .models import LoadedSkill, LoadedSkillResource, SkillCatalog, SkillDescriptor, SkillStatus


_MAX_PACKAGES = 100
_MAX_ROOT_ENTRIES = 10000
_MAX_SKILL_BYTES = 64 * 1024
_MAX_FRONTMATTER_BYTES = 8 * 1024
_MAX_RESOURCE_BYTES = 64 * 1024
_MAX_RESOURCE_FILE_BYTES = 1024 * 1024
_MAX_RESOURCE_LINES = 1000
_MAX_DISCOVERY_SECONDS = 5
_MAX_YAML_EVENTS = 2048
_MAX_YAML_DEPTH = 16
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_ALLOWED_FIELDS = frozenset({"name", "description", "license", "compatibility", "metadata"})
_EXECUTION_FIELDS = frozenset({"allowed-tools", "model", "hooks", "agents"})
_DENIED_RESOURCE_PARTS = frozenset({".git", ".ssh", ".aws", ".azure", ".kube", ".codex", ".devflow",
                                    ".env", "credentials", "credentials.json", "secrets.json"})


class SkillLoadError(ValueError):
    """A requested package or resource cannot be loaded as the frozen catalog declares."""


class _UniqueSafeLoader(yaml.SafeLoader):
    pass


def _mapping(loader: _UniqueSafeLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        if key_node.tag == "tag:yaml.org,2002:merge":
            raise SkillLoadError("SKILL_FRONTMATTER_UNSUPPORTED")
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in result
        except TypeError as error:
            raise SkillLoadError("SKILL_FRONTMATTER_INVALID") from error
        if duplicate:
            raise SkillLoadError("SKILL_FRONTMATTER_DUPLICATE_KEY")
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueSafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    cast(Any, _mapping),
)


@dataclass(frozen=True, slots=True)
class _ParsedDefinition:
    name: str
    description: str
    status: SkillStatus
    diagnostic: str | None


def _frontmatter(content: bytes) -> dict[str, Any]:
    if len(content) > _MAX_SKILL_BYTES:
        raise SkillLoadError("SKILL_LIMIT_EXCEEDED")
    try:
        text = content.decode("utf-8", errors="strict")
    except UnicodeError as error:
        raise SkillLoadError("SKILL_TEXT_UNSUPPORTED") from error
    if "\x00" in text:
        raise SkillLoadError("SKILL_TEXT_UNSUPPORTED")
    if text.startswith("---\r\n"):
        header_start = 5
    elif text.startswith("---\n"):
        header_start = 4
    else:
        raise SkillLoadError("SKILL_FRONTMATTER_INVALID")
    closing = re.search(r"(?m)^(?:---|\.\.\.)\r?$", text[header_start:])
    if closing is None:
        raise SkillLoadError("SKILL_FRONTMATTER_INVALID")
    end = header_start + closing.start()
    header = text[header_start:end].encode("utf-8")
    if len(header) > _MAX_FRONTMATTER_BYTES:
        raise SkillLoadError("SKILL_LIMIT_EXCEEDED")
    try:
        events = yaml.parse(header.decode("utf-8"), Loader=yaml.SafeLoader)
        count, depth = 0, 0
        for event in events:
            count += 1
            if count > _MAX_YAML_EVENTS:
                raise SkillLoadError("SKILL_LIMIT_EXCEEDED")
            if getattr(event, "anchor", None) is not None or getattr(event, "tag", None) is not None:
                raise SkillLoadError("SKILL_FRONTMATTER_UNSUPPORTED")
            if isinstance(event, yaml.events.AliasEvent):
                raise SkillLoadError("SKILL_FRONTMATTER_UNSUPPORTED")
            if isinstance(event, (yaml.events.MappingStartEvent, yaml.events.SequenceStartEvent)):
                depth += 1
                if depth > _MAX_YAML_DEPTH:
                    raise SkillLoadError("SKILL_LIMIT_EXCEEDED")
            elif isinstance(event, (yaml.events.MappingEndEvent, yaml.events.SequenceEndEvent)):
                depth -= 1
        value = yaml.load(header.decode("utf-8"), Loader=_UniqueSafeLoader)
    except SkillLoadError:
        raise
    except yaml.YAMLError as error:
        raise SkillLoadError("SKILL_FRONTMATTER_INVALID") from error
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise SkillLoadError("SKILL_FRONTMATTER_INVALID")
    return value


def _parse_definition(content: bytes) -> _ParsedDefinition:
    value = _frontmatter(content)
    name, description = value.get("name"), value.get("description")
    if (not isinstance(name, str) or len(name) > 64 or _NAME.fullmatch(name) is None
            or not isinstance(description, str) or not description.strip() or len(description) > 1024):
        raise SkillLoadError("SKILL_FRONTMATTER_INVALID")
    if any(field in value for field in _EXECUTION_FIELDS):
        return _ParsedDefinition(name, description, "unsupported", "SKILL_EXECUTION_EXTENSION_IGNORED")
    if value.keys() - _ALLOWED_FIELDS:
        return _ParsedDefinition(name, description, "unsupported", "SKILL_FRONTMATTER_FIELD_UNSUPPORTED")
    metadata = value.get("metadata", {})
    if not isinstance(metadata, dict) or len(metadata) > 32 or any(
        not isinstance(key, str) or not isinstance(item, (str, int, float, bool))
        for key, item in metadata.items()
    ):
        raise SkillLoadError("SKILL_FRONTMATTER_INVALID")
    for field in ("license", "compatibility"):
        if field in value and (not isinstance(value[field], str) or len(value[field]) > 1024):
            raise SkillLoadError("SKILL_FRONTMATTER_INVALID")
    return _ParsedDefinition(name, description, "available", None)


class SkillWorkspaceFactory(Protocol):
    """Open a fresh bounded reader before each registered-root identity check."""

    def __call__(self, root: str | Path, *, max_file_bytes: int = ...) -> WorkspaceReader: ...


class LocalSkillLoader:
    """Discover one explicitly registered root and load only hash-matched files."""

    def __init__(self, source_id: str, root: str | Path, root_identity: FileIdentity, *,
                 workspace_factory: SkillWorkspaceFactory) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", source_id):
            raise ValueError("source_id must be a bounded stable identifier")
        self.source_id = source_id
        self.root = Path(root)
        self.root_identity = root_identity
        self._workspace_factory = workspace_factory

    def discover(self) -> SkillCatalog:
        workspace = self._workspace_factory(self.root, max_file_bytes=_MAX_SKILL_BYTES)
        if workspace.root_identity != self.root_identity:
            raise WorkspaceError("WORKSPACE_IDENTITY_CHANGED", "Registered Skill root has changed.")
        started = time.monotonic()
        names: list[str] = []
        entry_count = 0
        with workspace.scandir(".") as entries:
            for name in entries:
                entry_count += 1
                if entry_count > _MAX_ROOT_ENTRIES:
                    return SkillCatalog(self.source_id, self.root_identity, (), True)
                if time.monotonic() - started > _MAX_DISCOVERY_SECONDS:
                    raise SkillLoadError("SKILL_DISCOVERY_LIMIT_EXCEEDED")
                attributes = entries.stat(name)
                if not (attributes.st_file_attributes & 0x400) and attributes.st_mode & 0o170000 == 0o040000:
                    names.append(name)
                    if len(names) > _MAX_PACKAGES:
                        return SkillCatalog(self.source_id, self.root_identity, (), True)
        descriptors: list[SkillDescriptor] = []
        for directory in sorted(names):
            if time.monotonic() - started > _MAX_DISCOVERY_SECONDS:
                raise SkillLoadError("SKILL_DISCOVERY_LIMIT_EXCEEDED")
            path = f"{directory}/SKILL.md"
            try:
                observed = workspace.inspect_file(path)
                if observed.content is None:
                    continue
                parsed = _parse_definition(observed.content)
                descriptors.append(SkillDescriptor(
                    self.source_id, f"{self.source_id}:{parsed.name}", directory, parsed.name, parsed.description,
                    observed.snapshot.sha256 or "", parsed.status, parsed.diagnostic,
                ))
            except SkillLoadError as error:
                descriptors.append(SkillDescriptor(self.source_id, f"{self.source_id}:{directory}", directory,
                    directory, "", "", "invalid", str(error)))
            except (OSError, WorkspaceError) as error:
                descriptors.append(SkillDescriptor(self.source_id, f"{self.source_id}:{directory}", directory,
                    directory, "", "", "invalid", getattr(error, "code", "SKILL_READ_UNAVAILABLE")))

        by_name: dict[str, list[int]] = {}
        for index, descriptor in enumerate(descriptors):
            if descriptor.status == "available":
                by_name.setdefault(descriptor.name, []).append(index)
        for indexes in by_name.values():
            if len(indexes) > 1:
                for index in indexes:
                    descriptor = descriptors[index]
                    descriptors[index] = SkillDescriptor(
                        descriptor.source_id, descriptor.skill_id, descriptor.package_path,
                        descriptor.name, descriptor.description,
                        descriptor.definition_hash, "invalid", "SKILL_NAME_CONFLICT",
                    )
        return SkillCatalog(self.source_id, self.root_identity, tuple(descriptors), False)

    def load(self, descriptor: SkillDescriptor) -> LoadedSkill:
        if (descriptor.source_id != self.source_id or descriptor.status != "available"
                or descriptor.skill_id != f"{self.source_id}:{descriptor.name}"
                or _NAME.fullmatch(descriptor.name) is None):
            raise SkillLoadError("SKILL_OUT_OF_SCOPE")
        workspace = self._workspace_factory(self.root, max_file_bytes=_MAX_SKILL_BYTES)
        if workspace.root_identity != self.root_identity:
            raise WorkspaceError("WORKSPACE_IDENTITY_CHANGED", "Registered Skill root has changed.")
        path = self._package_path(descriptor)
        observed = workspace.inspect_file(path)
        content = observed.content
        if content is None:
            raise SkillLoadError("SKILL_NOT_FOUND")
        if observed.snapshot.sha256 != descriptor.definition_hash:
            raise SkillLoadError("SKILL_CHANGED")
        parsed = _parse_definition(content)
        if parsed.status != "available" or parsed.name != descriptor.name:
            raise SkillLoadError("SKILL_CHANGED")
        text = content.decode("utf-8", errors="strict")
        return LoadedSkill(descriptor, descriptor.definition_hash, text, len(content))

    def load_resource(self, descriptor: SkillDescriptor, resource_path: str, *,
                      start_line: int = 1, line_count: int = 200) -> LoadedSkillResource:
        if (descriptor.source_id != self.source_id or descriptor.status != "available"
                or descriptor.skill_id != f"{self.source_id}:{descriptor.name}"
                or _NAME.fullmatch(descriptor.name) is None):
            raise SkillLoadError("SKILL_OUT_OF_SCOPE")
        try:
            relative = validate_relative_path(resource_path)
        except WorkspaceError as error:
            raise SkillLoadError("SKILL_PATH_DENIED") from error
        if not relative:
            raise SkillLoadError("SKILL_PATH_DENIED")
        if any(part.casefold() in _DENIED_RESOURCE_PARTS or part.casefold().startswith(".env.")
               or part.casefold().endswith((".pem", ".p12", ".pfx", ".key", ".keystore"))
               for part in relative):
            raise SkillLoadError("SKILL_PATH_DENIED")
        if (type(start_line) is not int or start_line < 1
                or type(line_count) is not int or not 1 <= line_count <= _MAX_RESOURCE_LINES):
            raise SkillLoadError("SKILL_LIMIT_EXCEEDED")
        self.load(descriptor)
        workspace = self._workspace_factory(self.root, max_file_bytes=_MAX_RESOURCE_FILE_BYTES)
        if workspace.root_identity != self.root_identity:
            raise WorkspaceError("WORKSPACE_IDENTITY_CHANGED", "Registered Skill root has changed.")
        path = f"{self._package_path(descriptor).split('/')[0]}/{'/'.join(relative)}"
        try:
            observed = workspace.inspect_file(path)
        except WorkspaceError as error:
            if error.code == "FILE_TOO_LARGE":
                raise SkillLoadError("SKILL_LIMIT_EXCEEDED") from error
            raise
        content = observed.content
        if content is None:
            raise SkillLoadError("SKILL_RESOURCE_NOT_FOUND")
        try:
            text = content.decode("utf-8", errors="strict")
            if "\x00" in text:
                raise UnicodeError("Binary text is unsupported.")
        except (UnicodeError, WorkspaceError) as error:
            raise SkillLoadError("SKILL_RESOURCE_UNSUPPORTED") from error
        lines = text.splitlines(keepends=True)
        if lines and start_line > len(lines):
            raise SkillLoadError("SKILL_RESOURCE_RANGE_INVALID")
        selected: list[str] = []
        selected_bytes = 0
        for line in lines[start_line - 1:start_line - 1 + line_count]:
            line_bytes = len(line.encode("utf-8"))
            if selected_bytes + line_bytes > _MAX_RESOURCE_BYTES:
                if not selected:
                    raise SkillLoadError("SKILL_LIMIT_EXCEEDED")
                break
            selected.append(line)
            selected_bytes += line_bytes
        end_line = start_line + len(selected) - 1
        truncated = end_line < len(lines)
        return LoadedSkillResource(descriptor, "/".join(relative), hashlib.sha256(content).hexdigest(),
                                   "".join(selected), selected_bytes, start_line, end_line, truncated)

    @staticmethod
    def _package_path(descriptor: SkillDescriptor) -> str:
        directory = descriptor.package_path
        validate_relative_path(directory)
        return f"{directory}/SKILL.md"
