"""Compose the canonical workspace registration use case for tests."""

from collections.abc import Callable

from devflow.application.common.health import HealthCapability
from devflow.application.workspaces.registration import WorkspaceRegistrationService
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.workspace_registration import SqliteWorkspaceRegistrationStore
from devflow.workspaces.models import WorkspaceRoot


def workspace_registration_service(
    database: SqliteDatabase,
    *,
    observe_root: Callable[[str], WorkspaceRoot],
    health: HealthCapability | None = None,
) -> WorkspaceRegistrationService:
    return WorkspaceRegistrationService(
        SqliteWorkspaceRegistrationStore(database),
        observe_root=observe_root,
        health=health,
    )
