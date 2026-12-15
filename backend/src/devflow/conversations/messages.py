"""Compatibility exports for the SQLite Message repository."""

from devflow.infrastructure.sqlite.repositories.messages import (
    MessageConflict as MessageConflict,
    MessageRepository as MessageRepository,
    MessageSourceUnavailable as MessageSourceUnavailable,
    document as _document,
)
