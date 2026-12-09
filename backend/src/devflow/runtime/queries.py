"""Bounded public Run projections and durable event pages from read snapshots."""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterable
from dataclasses import dataclass
import hashlib
import hmac
import secrets
import sqlite3
from time import monotonic
from typing import Any, cast

from contracts.api import validate_http_response
from contracts.events import validate_cursor, validate_event
from contracts import logical_observation_v1 as logical_observation
from contracts import logical_observation_v2
from contracts.validation import loads, validate
from devflow.conversations.messages import _document
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.database import _canonical_json
from devflow.runtime.budgets import read_budget
from devflow.runtime.accounting import read_loop_accounting
from devflow.runtime.ports.artifacts import ArtifactClassification, ArtifactRecord, ArtifactRef
from devflow.runtime.ports.storage import StorageError
from devflow.runtime.runs import run_projection
from devflow.runtime.run_limits import RunLimits, read_run_limits


class QueryError(StorageError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _limit(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise QueryError("INVALID_PAGE_LIMIT")


def _page(rows: Iterable[sqlite3.Row], project: Callable[[sqlite3.Row], dict[str, Any]],
          limit: int) -> tuple[list[dict[str, Any]], bool]:
    items: list[dict[str, Any]] = []
    size = 0
    for row in rows:
        item = project(row)
        length = len(_canonical_json(item).encode()) + 1
        if len(items) >= limit or size + length > 1024 * 1024:
            if not items:
                raise QueryError("RUN_PROJECTION_INCONSISTENT")
            return items, True
        size += length
        items.append(item)
    return items, False


@dataclass(frozen=True, slots=True)
class EventPage:
    events: tuple[dict[str, Any], ...]
    last_event_seq: int


class RunQueries:
    """No execution capability; callers authenticate before invoking these reads.

    Snapshot cursors expire when any visible Run fact advances or this instance
    restarts. A fresh snapshot is required then; pages never combine revisions.
    """

    def __init__(self, database: SqliteDatabase) -> None:
        self.database = database
        self._cursor_key = secrets.token_bytes(32)

    @staticmethod
    def _run(connection: sqlite3.Connection, run_id: str) -> sqlite3.Row:
        validate("common.schema.json", run_id, "Id", version=2)
        row = connection.execute("SELECT r.*,c.config_snapshot,c.config_hash FROM runs r JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?",
                                 (run_id,)).fetchone()
        if row is None:
            raise QueryError("RUN_NOT_FOUND")
        return cast(sqlite3.Row, row)

    def _cursor(self, row: sqlite3.Row, after: int, *, kind: str = "tools") -> str:
        raw = _canonical_json([row["id"], row["version"], row["last_event_seq"], kind, after]).encode()
        signature = hmac.digest(self._cursor_key, raw, "sha256")
        return base64.urlsafe_b64encode(signature + raw).decode().rstrip("=")

    def _after(self, row: sqlite3.Row, cursor: str | None, *, kind: str = "tools") -> int:
        if cursor is None:
            return 0
        try:
            if type(cursor) is not str or not 1 <= len(cursor) <= 2048:
                raise ValueError
            raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
            if len(raw) <= 32 or not hmac.compare_digest(raw[:32], hmac.digest(self._cursor_key, raw[32:], "sha256")):
                raise ValueError
            value = loads(raw[32:])
            if (type(value) is not list or len(value) != 5 or value[0] != row["id"] or value[3] != kind
                    or any(type(value[index]) is not int or value[index] < 1 for index in (1, 2, 4))):
                raise ValueError
        except (ValueError, TypeError):
            raise QueryError("INVALID_SNAPSHOT_CURSOR") from None
        if value[1:3] != [row["version"], row["last_event_seq"]]:
            raise QueryError("SNAPSHOT_CHANGED")
        return cast(int, value[4])

    def _artifact_cursor(self, row: sqlite3.Row, after: int, high_water: int, fingerprint: str) -> str:
        raw = _canonical_json([
            row["id"], row["version"], row["last_event_seq"], "artifacts", after, high_water, fingerprint,
        ]).encode()
        signature = hmac.digest(self._cursor_key, raw, "sha256")
        return base64.urlsafe_b64encode(signature + raw).decode().rstrip("=")

    def _artifact_after(self, row: sqlite3.Row, cursor: str | None) -> tuple[int, int, str | None]:
        if cursor is None:
            return 0, 0, None
        try:
            if type(cursor) is not str or not 1 <= len(cursor) <= 2048:
                raise ValueError
            raw = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
            if len(raw) <= 32 or not hmac.compare_digest(raw[:32], hmac.digest(self._cursor_key, raw[32:], "sha256")):
                raise ValueError
            value = loads(raw[32:])
            if (type(value) is not list or len(value) != 7 or value[0] != row["id"] or value[3] != "artifacts"
                    or any(type(value[index]) is not int or value[index] < 1 for index in (1, 2, 4, 5))
                    or value[4] > value[5]):
                raise ValueError
            validate("common.schema.json", value[6], "Hash", version=2)
        except (ValueError, TypeError):
            raise QueryError("INVALID_SNAPSHOT_CURSOR") from None
        if value[1:3] != [row["version"], row["last_event_seq"]]:
            raise QueryError("SNAPSHOT_CHANGED")
        return value[4], value[5], value[6]

    @staticmethod
    def _artifact(row: sqlite3.Row, run_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        fields = ("id", "run_id", "kind", "content_hash", "size", "created_at", "classification",
                  "source_artifact_id", "projection_rule_version")
        item = {key: row[key] for key in fields}
        source = {key: row["source_" + key] for key in fields}
        try:
            if (type(row["ordinal"]) is not int or row["ordinal"] < 1
                    or item["run_id"] != run_id or item["classification"] != "redacted_projection"
                    or source["id"] != item["source_artifact_id"] or source["run_id"] != run_id
                    or source["classification"] != "restricted_raw"
                    or row["projection_is_catalog"] or row["source_is_catalog"]):
                raise ValueError
            for metadata in (item, source):
                ArtifactRecord(metadata["run_id"], ArtifactRef(
                    metadata["id"], metadata["content_hash"], metadata["size"],
                    cast(ArtifactClassification, metadata["classification"]),
                ), metadata["source_artifact_id"], metadata["projection_rule_version"])
                if type(metadata["kind"]) is not str or not 1 <= len(metadata["kind"]) <= 128:
                    raise ValueError
                validate("common.schema.json", metadata["created_at"], "Timestamp", version=2)
            validate("api.schema.json", item, "Artifact", version=2)
        except (ValueError, TypeError):
            raise QueryError("RUN_PROJECTION_INCONSISTENT") from None
        return item, source

    def artifacts(self, run_id: str, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
        """List registered projections without granting access to their raw sources.

        The cursor fixes the ordered projection/source metadata collection as
        well as the Run revision. Registration need not advance the Run, so any
        collection change requires a fresh page, including a reused SQLite rowid.
        Only metadata is scanned; page memory and serialized bytes stay bounded.
        The SQL scan and per-row validation have a five-second work deadline.
        """
        _limit(limit)
        deadline = monotonic() + 5.0
        interrupted = False

        def progress() -> int:
            nonlocal interrupted
            if monotonic() >= deadline:
                interrupted = True
                return 1
            return 0

        def check_deadline() -> None:
            if monotonic() >= deadline:
                raise QueryError("ARTIFACT_QUERY_TIMEOUT")

        with self.database.snapshot() as connection:
            connection.set_progress_handler(progress, 1000)
            try:
                check_deadline()
                run = self._run(connection, run_id)
                after, expected_high_water, expected_fingerprint = self._artifact_after(run, cursor)
                rows = connection.execute(
                    "SELECT a.rowid AS ordinal,a.*,s.id AS source_id,s.run_id AS source_run_id,"
                    "s.kind AS source_kind,s.content_hash AS source_content_hash,s.size AS source_size,"
                    "s.created_at AS source_created_at,s.classification AS source_classification,"
                    "s.source_artifact_id AS source_source_artifact_id,"
                    "s.projection_rule_version AS source_projection_rule_version,"
                    "EXISTS(SELECT 1 FROM catalog_artifacts c WHERE c.id=a.id) AS projection_is_catalog,"
                    "EXISTS(SELECT 1 FROM catalog_artifacts c WHERE c.id=s.id) AS source_is_catalog "
                    "FROM artifacts a LEFT JOIN artifacts s ON s.id=a.source_artifact_id "
                    "WHERE a.run_id=? AND a.classification='redacted_projection' ORDER BY a.rowid",
                    (run_id,),
                )
                fingerprint = hashlib.sha256()
                items: list[dict[str, Any]] = []
                size = 0
                high_water = 0
                last = after
                more = False
                for row in rows:
                    check_deadline()
                    item, source = self._artifact(row, run_id)
                    high_water = row["ordinal"]
                    fingerprint.update(_canonical_json([high_water, item, source]).encode() + b"\n")
                    if high_water <= after or more:
                        continue
                    length = len(_canonical_json(item).encode()) + 1
                    if len(items) >= limit or size + length > 1024 * 1024:
                        if not items:
                            raise QueryError("RUN_PROJECTION_INCONSISTENT")
                        more = True
                        continue
                    items.append(item)
                    size += length
                    last = high_water
                check_deadline()
                digest = fingerprint.hexdigest()
                if expected_fingerprint is not None and (expected_high_water != high_water or expected_fingerprint != digest):
                    raise QueryError("SNAPSHOT_CHANGED")
                result = {"items": items, "next_cursor": self._artifact_cursor(run, last, high_water, digest) if more else None}
                validate_http_response("listArtifacts", 200, result, version=2)
                check_deadline()
                return result
            except sqlite3.DatabaseError as exc:
                if interrupted and getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                    raise QueryError("ARTIFACT_QUERY_TIMEOUT") from exc
                raise
            finally:
                connection.set_progress_handler(None, 0)

    @staticmethod
    def _inputs(connection: sqlite3.Connection, run: sqlite3.Row, after: int, limit: int) -> dict[str, Any]:
        from devflow.runtime.inputs import _input
        rows = connection.execute("SELECT * FROM run_input_entries WHERE run_id=? AND input_seq>? ORDER BY input_seq LIMIT ?",
                                  (run["id"], after, limit + 1))
        items, more = _page(rows, _input, limit)
        return {"items": items, "next_after_input_seq": items[-1]["input_seq"] if more else None,
                **{key: run[key] for key in ("received_input_seq", "applied_input_seq", "context_revision")}}

    @staticmethod
    def _approval(connection: sqlite3.Connection, run: sqlite3.Row) -> dict[str, Any] | None:
        if run["blocking_approval_id"] is None:
            return None
        row = connection.execute("SELECT a.*,p.request,p.binding_hash,p.expires_at,p.review FROM approvals a "
                                 "JOIN human_proposals p USING(request_id) WHERE a.id=? AND a.run_id=?",
                                 (run["blocking_approval_id"], run["id"])).fetchone()
        if row is None:
            raise QueryError("RUN_PROJECTION_INCONSISTENT")
        request = loads(row["request"])
        result = {"id": row["id"], "run_id": row["run_id"], "call_id": row["call_id"],
                  "approval_revision": row["revision"], "version": row["version"], "status": row["status"],
                  "decision": row["decision"], "decided_at": row["decided_at"],
                  "context_revision": request["context_revision"], "based_input_seq": request["based_input_seq"],
                  "binding_hash": row["binding_hash"], "expires_at": row["expires_at"], "review": loads(row["review"])}
        if row["invalidation_reason"] is not None:
            result["invalidation_reason"] = row["invalidation_reason"]
        return result

    @staticmethod
    def _question(connection: sqlite3.Connection, run: sqlite3.Row) -> dict[str, Any] | None:
        if run["blocking_question_id"] is None:
            return None
        row = connection.execute("SELECT q.*,p.question FROM questions q JOIN question_proposals p USING(request_id) "
                                 "WHERE q.id=? AND q.run_id=?", (run["blocking_question_id"], run["id"])).fetchone()
        if row is None:
            raise QueryError("RUN_PROJECTION_INCONSISTENT")
        result = cast(dict[str, Any], loads(row["question"]))
        result.update(question_id=row["id"], question_revision=row["revision"], version=row["version"], status=row["status"])
        if row["answer_input_id"] is not None:
            result["answer_input_id"] = row["answer_input_id"]
        if row["status"] == "withdrawn":
            result["withdrawal_reason"] = row["invalidation_reason"]
        return result

    def snapshot(self, run_id: str, *, limit: int = 50, tools_cursor: str | None = None,
                 changes_cursor: str | None = None, validation_cursor: str | None = None) -> dict[str, Any]:
        return self._snapshot(run_id, limit=limit, tools_cursor=tools_cursor, changes_cursor=changes_cursor,
                              validation_cursor=validation_cursor, logical=False)

    def logical_snapshot(self, run_id: str, *, limit: int = 50, tools_cursor: str | None = None,
                         changes_cursor: str | None = None, validation_cursor: str | None = None,
                         version: int = 1) -> dict[str, Any]:
        if type(version) is not int or version not in (1, 2):
            raise QueryError("INVALID_REQUEST")
        return self._snapshot(run_id, limit=limit, tools_cursor=tools_cursor, changes_cursor=changes_cursor,
                              validation_cursor=validation_cursor, logical=True, logical_version=version)

    @staticmethod
    def _mode(connection: sqlite3.Connection, run_id: str, *, logical: bool) -> RunLimits:
        limits = read_run_limits(connection, run_id)
        if (limits.mode == "loop_only.v1") != logical:
            raise QueryError("RUN_OBSERVATION_PROTOCOL_MISMATCH")
        return limits

    def _snapshot(self, run_id: str, *, limit: int, tools_cursor: str | None,
                  changes_cursor: str | None, validation_cursor: str | None, logical: bool,
                  logical_version: int = 1) -> dict[str, Any]:
        _limit(limit)
        # The validation ledger cannot issue a cursor until that use case exists.
        if validation_cursor is not None:
            raise QueryError("INVALID_SNAPSHOT_CURSOR")
        with self.database.snapshot() as connection:
            row = self._run(connection, run_id)
            self._mode(connection, run_id, logical=logical)
            after = self._after(row, tools_cursor)
            changes_after = self._after(row, changes_cursor, kind="changes")
            tools = connection.execute("SELECT rowid AS ordinal,* FROM tool_calls WHERE run_id=? AND rowid>? ORDER BY rowid LIMIT ?",
                                       (run_id, after, limit + 1)).fetchall()
            summaries = []
            for tool in tools[:limit]:
                summary = {"call_id": tool["id"], "tool_name": tool["tool_id"], "tool_version": tool["tool_version"],
                           "status": tool["status"], "context_revision": tool["context_revision"],
                           "based_input_seq": tool["based_input_seq"]}
                if tool["result_projection_id"] is not None:
                    summary["result_ref"] = tool["result_projection_id"]
                if tool["result"] is not None and loads(tool["result"]).get("kind") == "input_superseded":
                    summary["summary"] = "superseded_by_input"
                summaries.append(summary)
            changes = connection.execute(
                "SELECT s.rowid AS ordinal,s.id AS change_set_id,s.call_id,s.status,"
                "(SELECT count(*) FROM file_changes f WHERE f.change_set_id=s.id) AS file_count "
                "FROM change_sets s WHERE s.run_id=? AND s.rowid>? ORDER BY s.rowid LIMIT ?",
                (run_id, changes_after, limit + 1),
            ).fetchall()
            change_summaries = [{key: change[key] for key in ("change_set_id", "call_id", "status", "file_count")}
                                for change in changes[:limit]]
            messages, more_messages = _page(connection.execute("SELECT * FROM messages WHERE run_id=? ORDER BY ordinal LIMIT ?",
                                                                (run_id, limit + 1)), _document, limit)
            result: dict[str, Any] = {"run": run_projection(row, loads(row["config_snapshot"])),
                      "question": self._question(connection, row), "approval": self._approval(connection, row),
                      "inputs": self._inputs(connection, row, 0, limit),
                      "messages": {"items": messages, "next_cursor": messages[-1]["id"] if more_messages else None},
                      "tools": summaries, "changes": change_summaries, "validation_records": [],
                      "next_tools_cursor": self._cursor(row, tools[limit - 1]["ordinal"]) if len(tools) > limit else None,
                      "next_changes_cursor": self._cursor(row, changes[limit - 1]["ordinal"], kind="changes") if len(changes) > limit else None,
                      "next_validation_cursor": None}
            if logical:
                encode_snapshot = logical_observation_v2.encode_snapshot if logical_version == 2 else logical_observation.encode_snapshot
                approval = result["approval"]
                if logical_version == 1 and approval is not None:
                    validate("../approval-v2/approval.schema.json", approval, "Approval", version=2)
                    review = approval["review"]
                    if type(review["tool_version"]) is not int:
                        raise QueryError("RUN_PROJECTION_INCONSISTENT")
                    if (review["tool_name"] not in {"list_files", "read_file", "search_text", "apply_patch", "execute_process", "git_observe"}
                            or review["tool_version"] != 1):
                        raise QueryError("RUN_OBSERVATION_PROTOCOL_MISMATCH")
                result.update(contract_version=logical_observation_v2.CONTRACT_VERSION if logical_version == 2 else logical_observation.CONTRACT_VERSION,
                              accounting=read_loop_accounting(connection, run_id))
                encode_snapshot(result)
            else:
                result["budget"] = read_budget(connection, run_id)
                validate_http_response("getRun", 200, result, version=2)
            return result

    def inputs(self, run_id: str, *, after_input_seq: int = 0, limit: int = 50) -> dict[str, Any]:
        _limit(limit)
        if type(after_input_seq) is not int or not 0 <= after_input_seq <= 9007199254740991:
            raise QueryError("INVALID_INPUT_CURSOR")
        with self.database.snapshot() as connection:
            row = self._run(connection, run_id)
            if after_input_seq > row["received_input_seq"]:
                raise QueryError("INVALID_INPUT_CURSOR")
            result = self._inputs(connection, row, after_input_seq, limit)
            validate_http_response("listInputs", 200, result, version=2)
            return result

    def messages(self, session_id: str, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
        _limit(limit)
        validate("common.schema.json", session_id, "Id", version=2)
        with self.database.snapshot() as connection:
            if connection.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone() is None:
                raise QueryError("SESSION_NOT_FOUND")
            after = 0
            if cursor is not None:
                validate("common.schema.json", cursor, "Id", version=2)
                anchor = connection.execute("SELECT ordinal FROM messages WHERE session_id=? AND id=?", (session_id, cursor)).fetchone()
                if anchor is None:
                    raise QueryError("INVALID_MESSAGE_CURSOR")
                after = anchor["ordinal"]
            items, more = _page(connection.execute("SELECT * FROM messages WHERE session_id=? AND ordinal>? ORDER BY ordinal LIMIT ?",
                                                  (session_id, after, limit + 1)), _document, limit)
            result = {"items": items, "next_cursor": items[-1]["id"] if more else None}
            validate_http_response("listMessages", 200, result, version=2)
            return result

    def events(self, run_id: str, *, after_seq: int | None = None,
               last_event_id: str | None = None, limit: int = 100) -> EventPage:
        return self._events(run_id, after_seq=after_seq, last_event_id=last_event_id, limit=limit, logical=False)

    def logical_events(self, run_id: str, *, after_seq: int | None = None,
                       last_event_id: str | None = None, limit: int = 100) -> EventPage:
        return self._events(run_id, after_seq=after_seq, last_event_id=last_event_id, limit=limit, logical=True)

    def _events(self, run_id: str, *, after_seq: int | None, last_event_id: str | None,
                limit: int, logical: bool) -> EventPage:
        _limit(limit)
        if after_seq is not None and type(after_seq) is not int:
            raise QueryError("INVALID_EVENT_CURSOR")
        after = validate_cursor(run_id, after_seq, last_event_id)
        with self.database.snapshot() as connection:
            row = self._run(connection, run_id)
            limits = self._mode(connection, run_id, logical=logical)
            end = row["last_event_seq"]
            if after > end:
                raise QueryError("INVALID_EVENT_CURSOR")
            oldest = connection.execute("SELECT min(seq) FROM run_events WHERE run_id=?", (run_id,)).fetchone()[0]
            if after < end and (oldest is None or after + 1 < oldest):
                raise QueryError("EVENT_CURSOR_EXPIRED")
            records = connection.execute("SELECT * FROM run_events WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?",
                                         (run_id, after, limit)).fetchall()
            if len(records) != min(limit, end - after):
                raise QueryError("EVENT_HISTORY_INCONSISTENT")
            events = []
            for sequence, record in enumerate(records, start=after + 1):
                if record["seq"] != sequence:
                    raise QueryError("EVENT_HISTORY_INCONSISTENT")
                event = dict(record)
                event["payload"] = loads(event["payload"])
                if logical:
                    logical_observation.encode_event(event)
                    if event["run_version"] > row["version"]:
                        raise QueryError("EVENT_HISTORY_INCONSISTENT")
                    if event["schema_version"] == 3:
                        accounting = event["payload"]
                        if (accounting["limits_ref"] != row["config_hash"]
                                or accounting["limits"]["max_loops"] != limits.max_loops):
                            raise QueryError("EVENT_HISTORY_INCONSISTENT")
                else:
                    validate_event(event, version=2)
                events.append(event)
            return EventPage(tuple(events), end)
