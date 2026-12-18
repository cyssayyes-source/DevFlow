"""SQLite-backed Workbench query factory for tests and migration fixtures."""

from devflow.application.common.health import HealthCapability
from devflow.application.workbench.service import WorkbenchQueries
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.workbench import SqliteWorkbenchStore


def workbench_queries(
    database: SqliteDatabase,
    *,
    health: HealthCapability | None = None,
) -> WorkbenchQueries:
    """Build the application query service with its production SQLite adapter."""
    return WorkbenchQueries(SqliteWorkbenchStore(database), health=health)


def reopened_workbench_queries(path: str) -> WorkbenchQueries:
    """Reopen a database file to test persisted Workbench state."""
    return workbench_queries(SqliteDatabase(path))
