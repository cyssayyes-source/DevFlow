"""Visible messages staged with their durable events in a caller-owned UoW.

Input sources bind the immutable A5 ledger; model sources await A4 integration.
Runtime-authored summaries are internal inputs, never client-authored evidence.
"""

from __future__ import annotations

import hashlib
import sqlite3
from typing import Any, cast

from contracts.validation import validate
from devflow.infrastructure.sqlite.database import SqliteDatabase, SqliteUnitOfWork
from devflow.application.common.errors import StorageError


_PROVENANCE = (
    "source_model_step_id", "source_attempt_id", "source_input_entry_id",
    "based_input_seq", "context_revision", "usage_class", "superseded_reason",
)
_FIELDS = (
    "id", "session_id", "run_id", "role", "status", "version", "content", "content_ref",
    "content_hash", "content_offset", "partial_reason", "created_at", *_PROVENANCE,
)
_OPTIONAL = frozenset({"content", "content_ref", "content_hash", "partial_reason"})
_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


class MessageConflict(StorageError):
    """A message version, source, or lifecycle precondition no longer matches."""


class MessageSourceUnavailable(StorageError):
    """A4/A5 source ledgers are required before accepting sourced messages."""


def _document(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in _FIELDS if key not in _OPTIONAL or row[key] is not None}


def _validate_message(message: dict[str, Any]) -> None:
    validate("api.schema.json", message, "Message", version=2)
    if "content" in message:
        if len(message["content"]) != message["content_offset"]:
            raise ValueError("Message offsets must count Unicode code points")
        if "content_hash" in message and message["content_hash"] != hashlib.sha256(
            message["content"].encode("utf-8")
        ).hexdigest():
            raise ValueError("Message hash does not match visible text")
    if message["status"] != "partial" and "partial_reason" in message:
        raise ValueError("Only partial messages have a partial reason")


class MessageRepository:
    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    def get(self, message_id: str, *, session_id: str) -> dict[str, Any] | None:
        validate("common.schema.json", message_id, "Id", version=2)
        validate("common.schema.json", session_id, "Id", version=2)
        with self._database.snapshot() as connection:
            row = connection.execute(
                "SELECT * FROM messages WHERE id=? AND session_id=?", (message_id, session_id),
            ).fetchone()
            return None if row is None else _document(row)

    def list(
        self, *, session_id: str, limit: int = 50, cursor: str | None = None,
    ) -> dict[str, Any]:
        """Page in insertion order; a cursor must name a message in this Session."""
        validate("common.schema.json", session_id, "Id", version=2)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Message page limit must be between 1 and 100")
        with self._database.snapshot() as connection:
            after = 0
            if cursor is not None:
                validate("common.schema.json", cursor, "Id", version=2)
                anchor = connection.execute(
                    "SELECT ordinal FROM messages WHERE id=? AND session_id=?", (cursor, session_id),
                ).fetchone()
                if anchor is None:
                    raise MessageConflict("Message cursor does not belong to this Session")
                after = anchor["ordinal"]
            rows = connection.execute(
                "SELECT * FROM messages WHERE session_id=? AND ordinal>? ORDER BY ordinal LIMIT ?",
                (session_id, after, limit + 1),
            ).fetchall()
            items = [_document(row) for row in rows[:limit]]
            result = {"items": items, "next_cursor": items[-1]["id"] if len(rows) > limit else None}
            validate("api.schema.json", result, "MessagePage", version=2)
            return result

    def create(self, tx: SqliteUnitOfWork, message: dict[str, Any]) -> dict[str, Any]:
        """Stage a new immutable origin. Formal results must be newly authored."""
        with tx._operation():
            _validate_message(message)
            if message["version"] != 1 or message["usage_class"] == "superseded":
                raise MessageConflict("New messages require version 1 and a current usage")
            if any(message[key] is not None for key in _PROVENANCE[:2]):
                raise MessageSourceUnavailable("Message source ledger is not available")
            if message["source_input_entry_id"] is not None:
                origin = tx.execute("SELECT * FROM run_input_entries WHERE id=? AND run_id=?",
                                    (message["source_input_entry_id"], message["run_id"])).fetchone()
                if origin is None or (origin["message_id"], origin["message_text"], origin["message_hash"],
                                      origin["based_input_seq"], origin["context_revision"]) != (
                        message["id"], message.get("content"), message.get("content_hash"),
                        message["based_input_seq"], message["context_revision"]):
                    raise MessageSourceUnavailable("Message must match its real input origin")
            if message["role"] == "user" and message["status"] != "final":
                raise MessageConflict("User messages must be complete when accepted")
            if message["status"] == "draft" and message.get("content") != "":
                raise MessageConflict("A streaming message must begin with an empty inline draft")
            if message["run_id"] is not None:
                run = self._run(tx, message["run_id"])
                if (run["session_id"], run["applied_input_seq"], run["context_revision"]) != (
                    message["session_id"], message["based_input_seq"], message["context_revision"],
                ):
                    raise MessageConflict("Message does not match its Run and current context")
                if (message["usage_class"] == "run_result") != (run["status"] in _TERMINAL):
                    raise MessageConflict("Formal result creation belongs to Run termination")
            tx.execute(
                f"INSERT INTO messages ({', '.join(_FIELDS)}) VALUES ({', '.join('?' for _ in _FIELDS)})",
                tuple(message.get(key) for key in _FIELDS),
            )
            stored = self._current(tx, message["id"], message["session_id"], 1)
            if message["status"] != "draft":
                self._final_event(tx, stored, message["created_at"])
            return stored

    def append(
        self, tx: SqliteUnitOfWork, *, message_id: str, session_id: str,
        expected_version: int, start_offset: int, text: str, occurred_at: str,
    ) -> dict[str, Any]:
        with tx._operation():
            message = self._mutable(tx, message_id, session_id, expected_version)
            if message["status"] != "draft" or "content" not in message:
                raise MessageConflict("Only inline drafts can receive text")
            if type(start_offset) is not int or start_offset != message["content_offset"]:
                raise MessageConflict("Message append has a stale content offset")
            payload = {
                **self._provenance(message), "message_id": message_id,
                "message_version": expected_version + 1, "start_offset": start_offset,
                "end_offset": start_offset + len(text), "text": text,
            }
            validate("events.schema.json", payload, "MessageDelta", version=2)
            message["content"] += text
            message["content_offset"] = payload["end_offset"]
            message["version"] += 1
            if "content_hash" in message:
                message["content_hash"] = hashlib.sha256(message["content"].encode("utf-8")).hexdigest()
            _validate_message(message)
            tx.execute(
                "UPDATE messages SET content=?, content_hash=?, content_offset=?, version=? WHERE id=? AND version=?",
                (message["content"], message.get("content_hash"), message["content_offset"],
                 message["version"], message_id, expected_version),
            )
            self._event(tx, message, "message.delta", payload, occurred_at)
            return message

    def finalize(
        self, tx: SqliteUnitOfWork, *, message_id: str, session_id: str,
        expected_version: int, status: str, occurred_at: str,
        partial_reason: str | None = None, content_ref: str | None = None,
        content_hash: str | None = None,
    ) -> dict[str, Any]:
        """Close a draft; long text requires an already registered display projection.

        Projection publication and its offset verification occur before this UoW.
        The transaction verifies its immutable Run, classification and hash metadata.
        """
        with tx._operation():
            message = self._mutable(tx, message_id, session_id, expected_version)
            if message["status"] != "draft" or status not in {"final", "partial"}:
                raise MessageConflict("Only drafts can be finalized once")
            message.update(status=status, version=expected_version + 1)
            if partial_reason is not None:
                message["partial_reason"] = partial_reason
            if content_ref is not None:
                if content_hash != hashlib.sha256(message["content"].encode("utf-8")).hexdigest():
                    raise MessageConflict("Final projection must preserve the streamed visible text")
                message.pop("content", None)
                message["content_ref"] = content_ref
                message["content_hash"] = content_hash
            elif content_hash is not None:
                raise ValueError("Projection hash requires a projection reference")
            _validate_message(message)
            tx.execute(
                """UPDATE messages SET status=?, version=?, partial_reason=?, content=?,
                   content_ref=?, content_hash=? WHERE id=? AND version=?""",
                (status, message["version"], partial_reason, message.get("content"),
                 message.get("content_ref"), message.get("content_hash"), message_id, expected_version),
            )
            self._final_event(tx, message, occurred_at)
            return message

    def supersede(
        self, tx: SqliteUnitOfWork, *, message_id: str, session_id: str,
        expected_version: int, reason: str, occurred_at: str,
    ) -> dict[str, Any]:
        with tx._operation():
            message = self._mutable(tx, message_id, session_id, expected_version)
            if message["role"] != "assistant" or message["usage_class"] != "process":
                raise MessageConflict("Only process responses may become superseded")
            message.update(usage_class="superseded", superseded_reason=reason, version=expected_version + 1)
            _validate_message(message)
            tx.execute(
                "UPDATE messages SET usage_class='superseded', superseded_reason=?, version=? WHERE id=? AND version=?",
                (reason, message["version"], message_id, expected_version),
            )
            self._event(tx, message, "message.usage_changed", {
                **self._provenance(message), "message_id": message_id,
                "message_version": message["version"], "status": message["status"],
            }, occurred_at)
            return message

    @staticmethod
    def _provenance(message: dict[str, Any]) -> dict[str, Any]:
        return {key: message[key] for key in _PROVENANCE}

    @staticmethod
    def _run(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row:
        row = tx.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise MessageConflict("Message Run does not exist")
        return cast(sqlite3.Row, row)

    @staticmethod
    def _current(
        tx: SqliteUnitOfWork, message_id: str, session_id: str, expected_version: int,
    ) -> dict[str, Any]:
        validate("common.schema.json", message_id, "Id", version=2)
        validate("common.schema.json", session_id, "Id", version=2)
        validate("common.schema.json", expected_version, "Version", version=2)
        row = tx.execute("SELECT * FROM messages WHERE id=? AND session_id=?", (message_id, session_id)).fetchone()
        if row is None or row["version"] != expected_version:
            raise MessageConflict("Message is absent or has a different version")
        return _document(row)

    def _mutable(
        self, tx: SqliteUnitOfWork, message_id: str, session_id: str, expected_version: int,
    ) -> dict[str, Any]:
        message = self._current(tx, message_id, session_id, expected_version)
        if message["run_id"] is None or self._run(tx, message["run_id"])["status"] in _TERMINAL:
            raise MessageConflict("Message updates require a nonterminal Run")
        return message

    def _final_event(self, tx: SqliteUnitOfWork, message: dict[str, Any], occurred_at: str) -> None:
        if message["run_id"] is None:
            return
        payload = {
            **self._provenance(message), "message_id": message["id"],
            "message_version": message["version"], "status": message["status"],
            "content_offset": message["content_offset"],
        }
        payload.update({key: message[key] for key in _OPTIONAL if key in message})
        self._event(tx, message, "message.finalized", payload, occurred_at)

    def _event(
        self, tx: SqliteUnitOfWork, message: dict[str, Any], event_type: str,
        payload: dict[str, Any], occurred_at: str,
    ) -> None:
        run = self._run(tx, message["run_id"])
        tx.append_events({
            "transaction_id": tx.transaction_id, "run_id": run["id"],
            "expected_run_version": run["version"], "events": [{
                "run_id": run["id"], "seq": run["last_event_seq"] + 1, "type": event_type,
                "schema_version": 2, "run_version": run["version"],
                "occurred_at": occurred_at, "payload": payload,
            }],
        })
