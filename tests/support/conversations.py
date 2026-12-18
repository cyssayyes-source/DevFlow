"""Compose Session creation with the same SQLite store used at startup."""

from devflow.application.common.health import HealthCapability
from devflow.application.conversations.service import ConversationService
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.conversations import SqliteConversationStore


def conversation_service(
    database: SqliteDatabase, *, health: HealthCapability | None = None,
) -> ConversationService:
    return ConversationService(SqliteConversationStore(database), health=health)
