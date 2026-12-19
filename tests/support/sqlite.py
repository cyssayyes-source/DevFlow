"""Per-test business databases with a process-local pristine schema image."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories import agent_context, compaction, model_steps, skill_catalogs
from devflow.infrastructure.sqlite.repositories.runs import SqliteSchedulingLedger


@cache
def _schema_image() -> bytes:
    with TemporaryDirectory(dir=Path(__file__).resolve().parents[2]) as directory:
        path = Path(directory) / "template.sqlite3"
        SqliteDatabase(path).initialize()
        # initialize closes the last connection, checkpointing the WAL.
        if Path(f"{path}-wal").exists():
            raise RuntimeError("Test database still has an outstanding WAL")
        return path.read_bytes()


def fresh_database(path: Path) -> SqliteDatabase:
    """Use only for new databases. Upgrade and startup tests run real migrations."""
    image = _schema_image()
    with path.open("xb") as output:
        output.write(image)
    return SqliteDatabase(path)


def clear_schema_image_cache() -> None:
    """Clear the cached template before constructing a database at an older schema."""
    _schema_image.cache_clear()


@contextmanager
def historical_runtime(version: int) -> Iterator[None]:
    """Populate a pre-workspace-protection fixture without touching the current schema cache."""
    if not 1 <= version < 54:
        raise ValueError("Expected a schema before workspace protection")

    def database_at_version(path: Path) -> SqliteDatabase:
        database = SqliteDatabase(path)
        migrations = database._migrations()[:version]
        with patch.object(database, "_migrations", return_value=migrations):
            if database.initialize() != version:
                raise AssertionError(f"Missing migrations for schema {version}")
        return database

    # Migration 54 introduced maintenance claims. Older schedulers only saw Run claims.
    def busy(ledger: SqliteSchedulingLedger, workspace_id: str) -> bool:
        return ledger.tx.execute(
            "SELECT 1 FROM workspace_claims WHERE workspace_id=?", (workspace_id,)
        ).fetchone() is not None

    def unit_artifact(tx, run_id, source_id):
        return tx.execute(
            "SELECT a.kind,s.document,NULL AS skill_catalog_ref FROM artifacts a "
            "LEFT JOIN agent_context_snapshots s ON s.source_ref=a.id AND s.run_id=a.run_id "
            "WHERE a.id=? AND a.run_id=?", (source_id, run_id),
        ).fetchone()

    with ExitStack() as stack:
        stack.enter_context(patch("tests.runtime.support.fresh_database", database_at_version))
        stack.enter_context(patch.object(SqliteSchedulingLedger, "busy", busy))
        # The model fixtures exercise versions 36 through 40. These later
        # registrations did not yet exist. Keep all writes and migrations real.
        if version < 40:
            stack.enter_context(patch.object(agent_context, "unit_artifact", unit_artifact))
            stack.enter_context(patch.object(compaction, "successor", return_value=None))
            stack.enter_context(patch.object(compaction, "successor_binding", return_value=None))
            stack.enter_context(patch.object(compaction, "model_request", return_value=None))
            stack.enter_context(patch.object(compaction, "has_context", return_value=False))
            stack.enter_context(patch.object(compaction, "summary_for_task", return_value=None))
            stack.enter_context(patch.object(compaction, "has_fallback_for_original", return_value=False))
            stack.enter_context(patch.object(model_steps, "successor_registered", return_value=False))
            stack.enter_context(patch.object(skill_catalogs, "matching_sources", return_value=[]))
            stack.enter_context(patch.object(skill_catalogs, "for_run", return_value=None))
        yield
