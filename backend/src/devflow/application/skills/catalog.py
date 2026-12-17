"""Limits and source validation for immutable Run skill catalogs."""

from collections.abc import Callable
from dataclasses import dataclass

from devflow.application.common.errors import AdmissionDenied
from devflow.skills.models import SkillCatalog
from devflow.skills.run_catalog import RunSkillCatalog
from devflow.workspaces.models import WorkspaceError

SKILL_CATALOG_KIND = "skill_run_catalog"


def encode_catalog(catalogs: tuple[SkillCatalog, ...]) -> bytes:
    if len(catalogs) > 16:
        raise AdmissionDenied("SKILL_SOURCE_LIMIT_EXCEEDED")
    raw = RunSkillCatalog(catalogs).encode()
    if len(raw) > 1_000_000:
        raise AdmissionDenied("SKILL_CATALOG_LIMIT_EXCEEDED")
    return raw


def validate_catalog(content: bytes, validate_snapshot: Callable[[SkillCatalog], None]) -> RunSkillCatalog:
    try:
        catalog = RunSkillCatalog.decode(content)
        for snapshot in catalog.snapshots:
            validate_snapshot(snapshot)
    except WorkspaceError as error:
        code = "CONTEXT_SOURCE_INVALIDATED" if error.code == "SKILL_DISABLED" else "CONTEXT_SOURCE_CHANGED"
        raise AdmissionDenied(code) from error
    except ValueError as error:
        raise AdmissionDenied("SKILL_CATALOG_CORRUPT") from error
    return catalog


@dataclass(frozen=True, slots=True)
class CatalogBinding:
    workspace_id: str
    artifact_id: str
    content_hash: str
    artifact_kind: str | None
    artifact_hash: str | None

    def verified_id(self, workspace_id: str, *, loading: bool = False) -> str:
        if self.workspace_id != workspace_id:
            raise AdmissionDenied("SKILL_CATALOG_UNAVAILABLE" if loading else "CONTEXT_IDENTITY_CONFLICT")
        if self.artifact_kind != SKILL_CATALOG_KIND or self.artifact_hash != self.content_hash:
            raise AdmissionDenied("SKILL_CATALOG_CORRUPT")
        return self.artifact_id
