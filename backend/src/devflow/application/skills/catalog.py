"""Limits and source validation for immutable Run skill catalogs."""

from collections.abc import Callable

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
