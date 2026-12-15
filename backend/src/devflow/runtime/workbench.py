"""Compatibility constructor for callers migrating to the injected workbench store."""

from devflow.application.common.health import HealthCapability
from devflow.application.workbench.service import WorkbenchQueries as _WorkbenchQueries
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.workbench import SESSION_QUERY as _SESSION_QUERY, SqliteWorkbenchStore

__all__ = ["WorkbenchQueries", "_SESSION_QUERY"]


class WorkbenchQueries(_WorkbenchQueries):
    def __init__(self, database: SqliteDatabase, *, health: HealthCapability | None = None) -> None:
        super().__init__(SqliteWorkbenchStore(database), health=health)
