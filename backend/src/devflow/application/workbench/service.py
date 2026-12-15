"""Bounded discovery from one business snapshot, with instance-bound cursors."""

from __future__ import annotations

import base64
import hmac
import secrets
import sqlite3
from typing import Any

from contracts.api import validate_http_response
from contracts.validation import ContractError, loads, validate
from contracts.workbench_v1 import validate_workbench
from devflow.application.workbench.queries import Collection, WorkbenchStore
from devflow.application.common.serialization import canonical_json
from devflow.application.common.health import HealthCapability
from devflow.application.common.errors import QueryError, StorageError
from devflow.application.runs.ports import RunRow
from devflow.application.runs.projections import run_projection


_MAX_PAGE_BYTES = 1024 * 1024
_MAX_ROWID = 9223372036854775807


class WorkbenchQueries:
    """Cursors fix collection membership, not subsequent Run state changes.

    Each page projects current facts in one read snapshot. New entities created
    after the first page are discovered on refresh; cursors expire on restart.
    """

    def __init__(self, store: WorkbenchStore, *, health: HealthCapability | None = None) -> None:
        self._store, self._health = store, health
        self._cursor_key = secrets.token_bytes(32)

    def _cursor(self, collection: Collection, after: int, upper: int) -> str:
        raw = canonical_json([1, collection, after, upper]).encode()
        signed = hmac.digest(self._cursor_key, raw, "sha256") + raw
        return base64.urlsafe_b64encode(signed).decode().rstrip("=")

    def _position(self, collection: Collection, cursor: str) -> tuple[int, int]:
        try:
            if type(cursor) is not str or not 1 <= len(cursor) <= 2048:
                raise ValueError
            raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
            if (len(raw) <= 32 or base64.urlsafe_b64encode(raw).decode().rstrip("=") != cursor
                    or not hmac.compare_digest(raw[:32], hmac.digest(self._cursor_key, raw[32:], "sha256"))):
                raise ValueError
            value = loads(raw[32:])
            if (type(value) is not list or len(value) != 4 or value[:2] != [1, collection]
                    or any(type(item) is not int for item in value[2:])
                    or not 1 <= value[2] <= value[3] <= _MAX_ROWID):
                raise ValueError
            return value[2], value[3]
        except (TypeError, ValueError):
            raise QueryError("INVALID_WORKBENCH_CURSOR") from None

    @staticmethod
    def _session(row: RunRow) -> dict[str, Any]:
        current = None
        if row["id"] is not None:
            if row["configuration_run_id"] is None:
                raise QueryError("WORKBENCH_PROJECTION_INCONSISTENT")
            current = run_projection(row, {
                "execution_mode": row["configured_execution_mode"], "model": {
                    "provider_id": row["configured_provider_id"], "model_id": row["configured_model_id"],
                    "api_profile": row["configured_api_profile"],
                },
            })
        return {"id": row["session_id_value"], "workspace_id": row["session_workspace_id"],
                "title": row["title"], "created_at": row["session_created_at"],
                "archived_at": row["archived_at"], "current_run": current}

    def _page(self, collection: Collection, cursor: str | None, limit: int) -> dict[str, Any]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise QueryError("INVALID_PAGE_LIMIT")
        position = None if cursor is None else self._position(collection, cursor)
        try:
            upper, rows = self._store.page(collection, position, limit + 1)
            after = position[0] if position else 0
            items: list[dict[str, Any]] = []
            # Leave room for the page envelope and the bounded signed cursor.
            size = 4096
            for row in rows:
                if len(items) >= limit:
                    break
                item = self._session(row) if collection == "sessions" else {
                    key: row[key] for key in ("id", "name", "canonical_root", "created_at")}
                length = len(canonical_json(item).encode()) + 1
                if size + length > _MAX_PAGE_BYTES:
                    if not items:
                        raise QueryError("WORKBENCH_PROJECTION_INCONSISTENT")
                    break
                validate("api.schema.json", item, "Session" if collection == "sessions" else "Workspace", version=2)
                size += length
                items.append(item)
                after = row["ordinal"]
            result = {"items": items, "next_cursor":
                      self._cursor(collection, after, upper) if len(items) < len(rows) else None}
        except QueryError:
            raise
        except ContractError:
            raise QueryError("WORKBENCH_PROJECTION_INCONSISTENT") from None
        except (sqlite3.DatabaseError, StorageError):
            if self._health is not None:
                self._health.storage_fault("WORKBENCH_STORAGE_FAILED")
            raise
        if collection == "sessions":
            validate_http_response("listSessions", 200, result, version=2)
        else:
            validate_workbench("WorkspacePage", result)
        return result

    def workspaces(self, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
        return self._page("workspaces", cursor, limit)

    def sessions(self, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
        return self._page("sessions", cursor, limit)
