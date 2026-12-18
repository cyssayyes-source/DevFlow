"""Compatibility constructor for the application workspace registration use case."""

from collections.abc import Callable

from devflow.application.common.health import HealthCapability
from devflow.application.workspaces.registration import WorkspaceRegistrationService
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.workspace_registration import SqliteWorkspaceRegistrationStore
from devflow.workspaces.models import WorkspaceRoot as WorkspaceRoot


class WorkspaceService(WorkspaceRegistrationService):
    def __init__(self, database: SqliteDatabase, *, observe_root: Callable[[str], WorkspaceRoot],
                 health: HealthCapability | None = None) -> None:
        super().__init__(SqliteWorkspaceRegistrationStore(database), observe_root=observe_root, health=health)
