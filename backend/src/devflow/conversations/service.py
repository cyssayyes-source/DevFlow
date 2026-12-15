"""Compatibility constructor for SQLite-backed Session creation."""

from devflow.application.common.health import HealthCapability
from devflow.application.conversations.service import ConversationService as ApplicationConversationService
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.conversations import SqliteConversationStore


class ConversationService(ApplicationConversationService):
    def __init__(self, database: SqliteDatabase, *, health: HealthCapability | None = None) -> None:
        super().__init__(SqliteConversationStore(database), health=health)
