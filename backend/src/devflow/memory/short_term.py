"""Read-only assembly of Session continuity for the Short-Term Memory layer.

This adapter deliberately reads only committed business facts. It does not
publish summaries, mutate messages, or make a checkpoint authoritative.
"""

from __future__ import annotations

from dataclasses import asdict
import json
import sqlite3
from typing import Any
from hashlib import sha256

from contracts.validation import ContractError, validate
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.short_term_memory import (
    message_ordinal, message_page, run_events, run_session,
)
from devflow.memory.continuity import read_continuity
from devflow.memory.layers import ShortTermMemorySnapshot
from devflow.memory.models import MemoryAccess

_MAX_PAGE = 100
_MAX_EVENTS = 64


class ShortTermMemoryError(RuntimeError):
    """Base error for an unavailable or inconsistent Session projection."""


class ShortTermMemoryConflict(ShortTermMemoryError):
    """The requested Run, Session, or cursor no longer has the same identity."""


def _identifier(value: str, name: str) -> str:
    try:
        validate("common.schema.json", value, "Id", version=2)
    except (ContractError, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid {name}") from exc
    return value


def _digest(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(encoded).hexdigest()


def _page_limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= _MAX_PAGE:
        raise ValueError("Short-term memory page limit must be between 1 and 100")
    return value


def _event_limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= _MAX_EVENTS:
        raise ValueError("Short-term memory event limit is invalid")
    return value


def _message_facts(row: sqlite3.Row) -> dict[str, Any]:
    facts = dict(row)
    content = facts.pop("content")
    if content is not None:
        digest = sha256(content.encode()).hexdigest()
        if facts["content_hash"] not in (None, digest):
            raise ShortTermMemoryConflict("Message content hash differs from its source")
        facts["content_hash"] = digest
    return facts


class ShortTermMemoryAssembler:
    """Read a dynamic Session page and Run-local recovery hints.

    Paging never selects model inputs. Run history remains frozen by run_inputs
    and run_source_messages and is independently checked by the runtime.
    """

    def __init__(
        self,
        database: SqliteDatabase,
        *,
        access: MemoryAccess,
    ) -> None:
        self._database = database
        if not isinstance(access, MemoryAccess):
            raise TypeError("Short-term memory requires authorized workspace grants")
        self._access = access

    def snapshot(
        self,
        *,
        session_id: str,
        run_id: str,
        input_cursor: tuple[int, int] | None = None,
        message_cursor: str | None = None,
        limit: int = 50,
        event_limit: int = 32,
    ) -> ShortTermMemorySnapshot:
        session_id = _identifier(session_id, "session_id")
        run_id = _identifier(run_id, "run_id")
        if input_cursor is not None and (
            not isinstance(input_cursor, tuple) or len(input_cursor) != 2
            or any(type(value) is not int or value < 0 for value in input_cursor)
        ):
            raise ValueError("Invalid Run input cursor")
        if message_cursor is not None:
            message_cursor = _identifier(message_cursor, "message_cursor")
        limit = _page_limit(limit)
        event_limit = _event_limit(event_limit)

        with self._database.snapshot() as reader:
            run = run_session(reader, run_id, session_id)
            if run is None or run["archived_at"] is not None:
                raise ShortTermMemoryConflict("Run Session is unavailable")
            if run["workspace_id"] not in self._access.workspace_ids:
                raise ShortTermMemoryConflict("Run Workspace is unavailable")

            current_input_cursor = (run["applied_input_seq"], run["context_revision"])
            if input_cursor is not None and input_cursor != current_input_cursor:
                raise ShortTermMemoryConflict("Run input cursor changed")

            message_anchor: int | None = None
            if message_cursor is not None:
                message_anchor = message_ordinal(reader, message_cursor, session_id)
                if message_anchor is None:
                    raise ShortTermMemoryConflict("Short-term message cursor is unavailable")

            # Stream bodies through the digest instead of retaining a page of text.
            direction = "DESC" if message_anchor is None else "ASC"
            rows = message_page(reader, session_id, message_anchor or 0, direction, limit)
            messages = [_message_facts(row) for row in rows]
            if message_anchor is None:
                messages.reverse()
            continuity = read_continuity(reader, run)
            events = run_events(reader, run_id, event_limit)

        # Keep only opaque references in the DTO, while the source hash binds
        # the selected message versions and event payloads to this snapshot.
        message_refs = tuple(row["id"] for row in messages)
        event_refs = tuple(f"event:{run_id}:{row['seq']}" for row in reversed(events))
        coverage = None if not messages else (messages[0]["ordinal"], messages[-1]["ordinal"])
        source_hash = _digest({
            "session_id": session_id,
            "run_id": run_id,
            "input_cursor": current_input_cursor,
            "message_cursor": message_cursor,
            "run": {
                "workspace_id": run["workspace_id"],
                "applied_input_seq": run["applied_input_seq"],
                "context_revision": run["context_revision"],
                "last_event_seq": run["last_event_seq"],
                "status": run["status"],
            },
            "messages": messages,
            "execution_epoch": run["execution_epoch"],
            "continuity": asdict(continuity),
            "events": [
                {
                    "seq": row["seq"], "type": row["type"], "schema_version": row["schema_version"],
                    "run_version": row["run_version"], "occurred_at": row["occurred_at"],
                    "payload_sha256": sha256(row["payload"].encode("utf-8")).hexdigest(),
                } for row in reversed(events)
            ],
            "format": "devflow.short-term-snapshot.v1",
        })
        return ShortTermMemorySnapshot(
            session_id=session_id,
            run_id=run_id,
            input_cursor=current_input_cursor,
            selected_message_refs=message_refs,
            partial_message_refs=tuple(row["id"] for row in messages if row["status"] == "partial"),
            checkpoint_ref=continuity.checkpoint_id,
            checkpoint_version=continuity.position_hash,
            summary_refs=(continuity.history_id,) if continuity.history_id else (),
            summary_manifest_ref=continuity.manifest_id,
            message_cursor=message_cursor,
            recent_events=event_refs,
            coverage=coverage,
            source_hash=source_hash,
        )
