"""Read a frozen Run directory through the current registered source."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from .catalog import SkillCatalogProjection, search_catalog
from .loader import LocalSkillLoader, SkillLoadError
from .models import LoadedSkill, SkillCatalog, SkillDescriptor
from devflow.tools.validation import canonical_bytes


@dataclass(frozen=True, slots=True)
class RunSkillCatalog:
    """Immutable metadata from all explicitly registered sources for one Run."""

    snapshots: tuple[SkillCatalog, ...]

    def __post_init__(self) -> None:
        if (type(self.snapshots) is not tuple or len(self.snapshots) > 16
                or any(type(item) is not SkillCatalog for item in self.snapshots)
                or len({item.source_id for item in self.snapshots}) != len(self.snapshots)):
            raise ValueError("A bounded unique set of frozen Skill sources is required")

    def document(self) -> dict[str, object]:
        return {"format": "devflow.skill-run-catalog.v1", "snapshots": [
            {"source_id": item.source_id, "root_identity": {"volume": item.root_identity.volume,
                "file_id": item.root_identity.file_id}, "config_version": item.config_version,
             "scope": item.scope, "workspace_id": item.workspace_id, "truncated": item.truncated,
             "descriptors": [{"source_id": descriptor.source_id, "skill_id": descriptor.skill_id,
                "package_path": descriptor.package_path, "name": descriptor.name,
                "description": descriptor.description, "definition_hash": descriptor.definition_hash,
                "status": descriptor.status, "diagnostic": descriptor.diagnostic}
                for descriptor in item.descriptors]}
            for item in self.snapshots]}

    def encode(self) -> bytes:
        return canonical_bytes(self.document())

    @classmethod
    def decode(cls, content: bytes) -> RunSkillCatalog:
        from contracts.validation import loads
        from devflow.runtime.ports.workspace import FileIdentity

        try:
            document = loads(content)
            if type(document) is not dict or set(document) != {"format", "snapshots"} \
                    or document["format"] != "devflow.skill-run-catalog.v1" \
                    or type(document["snapshots"]) is not list or len(document["snapshots"]) > 16:
                raise ValueError
            snapshots = []
            for snapshot in document["snapshots"]:
                if type(snapshot) is not dict or set(snapshot) != {"source_id", "root_identity", "config_version",
                        "scope", "workspace_id", "truncated", "descriptors"}:
                    raise ValueError
                root = snapshot["root_identity"]
                if (type(root) is not dict or set(root) != {"volume", "file_id"}
                        or type(root["volume"]) is not int or root["volume"] < 0
                        or type(root["file_id"]) is not int or root["file_id"] < 0):
                    raise ValueError
                descriptors = snapshot["descriptors"]
                if type(descriptors) is not list or len(descriptors) > 100:
                    raise ValueError
                parsed = []
                for item in descriptors:
                    if type(item) is not dict or set(item) != {"source_id", "skill_id", "package_path", "name",
                            "description", "definition_hash", "status", "diagnostic"}:
                        raise ValueError
                    parsed.append(SkillDescriptor(**item))
                snapshots.append(SkillCatalog(snapshot["source_id"], FileIdentity(**root), tuple(parsed),
                    snapshot["truncated"], snapshot["config_version"], snapshot["scope"], snapshot["workspace_id"]))
            if cls(tuple(snapshots)).encode() != content:
                raise ValueError
            return cls(tuple(snapshots))
        except (KeyError, TypeError, ValueError, UnicodeError) as error:
            raise SkillLoadError("SKILL_CATALOG_CORRUPT") from error

    def project(self, *, limit: int = 20) -> SkillCatalogProjection:
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("limit must be between 1 and 20")
        descriptors = sorted((descriptor for snapshot in self.snapshots for descriptor in snapshot.descriptors
                              if descriptor.status == "available"), key=lambda item: (
            item.name.casefold(), item.source_id, item.skill_id))
        truncated = any(snapshot.truncated for snapshot in self.snapshots)
        selected: list[SkillDescriptor] = []
        total = len(descriptors)
        for descriptor in descriptors:
            if len(selected) == limit:
                break
            candidate = SkillCatalogProjection(tuple((*selected, descriptor)), total,
                total - len(selected) - 1, truncated)
            if len(candidate.prompt().encode("utf-8")) <= 16 * 1024:
                selected.append(descriptor)
        return SkillCatalogProjection(tuple(selected), total, total - len(selected), truncated)

    def search(self, query: str, *, limit: int = 20) -> SkillCatalogProjection:
        if not isinstance(query, str) or not query.strip() or len(query) > 512:
            raise ValueError("query must be non-empty and at most 512 characters")
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("limit must be between 1 and 20")
        # Search each source independently, then merge stable qualified results.
        projections = tuple(search_catalog(snapshot, query, limit=20) for snapshot in self.snapshots)
        ranked = ((rank, item) for result in projections
                  for rank, item in enumerate(result.entries))
        entries = tuple(item for _, item in sorted(ranked, key=lambda pair: (
            pair[0], pair[1].name.casefold(), pair[1].source_id, pair[1].skill_id)))[:limit]
        total = sum(item.available_count for item in projections)
        return SkillCatalogProjection(entries, total, max(0, total - len(entries)),
                                      any(item.source_truncated for item in projections))

    def read(self, skill_id: str, expected_definition_hash: str, *,
             current_source: Callable[[str], LocalSkillLoader | None]) -> LoadedSkill:
        # Tool calls accept exactly the qualified ID from the directory.
        candidates = tuple(item for snapshot in self.snapshots for item in snapshot.descriptors
                           if item.status == "available" and item.skill_id == skill_id)
        if len(candidates) != 1:
            raise SkillLoadError("SKILL_NOT_FOUND")
        descriptor = candidates[0]
        if descriptor.definition_hash != expected_definition_hash:
            raise SkillLoadError("SKILL_CHANGED")
        loader = current_source(descriptor.source_id)
        if loader is None:
            raise SkillLoadError("SKILL_DISABLED")
        snapshot = next(item for item in self.snapshots if item.source_id == descriptor.source_id)
        if loader.source_id != snapshot.source_id or loader.root_identity != snapshot.root_identity:
            raise SkillLoadError("SKILL_CHANGED")
        return loader.load(descriptor)
