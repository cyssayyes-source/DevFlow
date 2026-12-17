"""Storage for frozen per-Run skill catalogs."""

from devflow.application.common.artifacts import ArtifactRef
from devflow.application.skills.catalog import CatalogBinding
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.tools.validation import canonical_bytes


_BINDING = """
    SELECT c.workspace_id, c.artifact_id, c.content_hash, a.kind, a.content_hash
    FROM run_skill_catalogs c
    LEFT JOIN artifacts a ON a.id = c.artifact_id AND a.run_id = c.run_id
    WHERE c.run_id = ?
"""


def for_run(tx: SqliteUnitOfWork, run_id: str) -> CatalogBinding | None:
    row = tx.execute(_BINDING, (run_id,)).fetchone()
    return CatalogBinding(*row) if row is not None else None


def insert(tx: SqliteUnitOfWork, run_id: str, workspace_id: str, artifact: ArtifactRef, now: str) -> None:
    tx.execute(
        "INSERT INTO run_skill_catalogs VALUES (?,?,?,?,?)",
        (run_id, workspace_id, artifact.artifact_id, artifact.sha256, now),
    )


def matching_sources(tx: SqliteUnitOfWork, run_id: str, source_ids: tuple[str, ...]) -> list[CatalogBinding]:
    rows = tx.execute(
        _BINDING + " AND c.artifact_id IN (SELECT value FROM json_each(?))",
        (run_id, canonical_bytes(list(source_ids)).decode()),
    )
    return [CatalogBinding(*row) for row in rows]
