"""Frozen read routes; execution and control are separate runtime capabilities."""

from __future__ import annotations

from dataclasses import dataclass
import re
import sqlite3
from typing import Any
from urllib.parse import parse_qsl
from uuid import uuid4

from contracts.api import validate_http_request, validate_http_response
from contracts.events import validate_cursor
from contracts.validation import ContractError
from devflow.application.common.serialization import canonical_json
from devflow.application.common.health import HealthCapability
from devflow.application.common.errors import StorageError
from devflow.application.common.errors import QueryError
from devflow.application.runs.queries import EventPage, RunReadQueries


_ROUTES = (
    (re.compile(r"/runs/([A-Za-z0-9][A-Za-z0-9_-]{0,127})\Z"), "getRun"),
    (re.compile(r"/runs/([A-Za-z0-9][A-Za-z0-9_-]{0,127})/inputs\Z"), "listInputs"),
    (re.compile(r"/runs/([A-Za-z0-9][A-Za-z0-9_-]{0,127})/artifacts\Z"), "listArtifacts"),
    (re.compile(r"/runs/([A-Za-z0-9][A-Za-z0-9_-]{0,127})/events\Z"), "streamRunEvents"),
    (re.compile(r"/sessions/([A-Za-z0-9][A-Za-z0-9_-]{0,127})/messages\Z"), "listMessages"),
)
_NUMBERS = frozenset({"limit", "after_input_seq", "after_seq"})
_API_PREFIX = "/api/v2"
LOGICAL_PREFIX = "/logical-observation/v1"
LOGICAL_V2_PREFIX = "/logical-observation/v2"
_DECIMAL = re.compile(r"(?:0|[1-9][0-9]{0,15})\Z")
_STATUS = {"RUN_NOT_FOUND": 404, "INVALID_SNAPSHOT_CURSOR": 422, "INVALID_INPUT_CURSOR": 422,
           "SESSION_NOT_FOUND": 404, "INVALID_MESSAGE_CURSOR": 422,
           "INVALID_EVENT_CURSOR": 422, "INVALID_PAGE_LIMIT": 422, "SNAPSHOT_CHANGED": 409,
           "RUN_OBSERVATION_PROTOCOL_MISMATCH": 409,
           "EVENT_CURSOR_EXPIRED": 410, "EVENT_HISTORY_INCONSISTENT": 503,
           "RUN_PROJECTION_INCONSISTENT": 503, "METHOD_NOT_ALLOWED": 405,
           "ARTIFACT_QUERY_TIMEOUT": 503,
           "INVALID_REQUEST": 422, "AUTHENTICATION_REQUIRED": 401, "ORIGIN_FORBIDDEN": 403,
           "SERVICE_UNAVAILABLE": 503, "STREAM_CAPACITY_EXCEEDED": 429, "NOT_FOUND": 404,
           "PAYLOAD_TOO_LARGE": 413, "INTERNAL_ERROR": 500, "REQUEST_TIMEOUT": 408,
           "UNSUPPORTED_MEDIA_TYPE": 415, "HEADERS_TOO_LARGE": 431,
           "WORKSPACE_CONFLICT": 409, "WORKSPACE_NOT_FOUND": 404,
           "WORKSPACE_IDENTITY_UNAVAILABLE": 422, "WORKSPACE_UNAVAILABLE": 422,
           "WORKSPACE_ROOT_PROTECTED": 403, "WORKSPACE_ROOT_INVALID": 422,
           "PATH_INVALID": 422, "PATH_NOT_FOUND": 422, "PATH_ALIAS_REJECTED": 422,
           "PATH_OUTSIDE_WORKSPACE": 422, "PATH_REPARSE_POINT": 422, "PATH_IDENTITY_CHANGED": 422,
           "EXECUTION_CAPABILITY_UNAVAILABLE": 422,
           "BACKEND_NOT_READY": 503, "ADMISSION_CLOSED": 503, "LIFECYCLE_INGRESS_CLOSED": 503,
           "INVALID_WORKBENCH_CURSOR": 422, "WORKBENCH_PROJECTION_INCONSISTENT": 503}


@dataclass(frozen=True, slots=True)
class ObservationRequest:
    operation: str
    identifier: str
    query: dict[str, Any]
    logical_version: int = 1


def is_observation_path(path: str) -> bool:
    return path == _API_PREFIX or path.startswith(_API_PREFIX + "/") or is_logical_observation_path(path)


def is_logical_observation_path(path: str) -> bool:
    return any(path == prefix or path.startswith(prefix + "/") for prefix in (LOGICAL_PREFIX, LOGICAL_V2_PREFIX))


def parse_logical_observation(method: str, path: str, query: str, last_event_id: str | None) -> ObservationRequest:
    prefix = next((value for value in (LOGICAL_PREFIX, LOGICAL_V2_PREFIX) if path.startswith(value + "/")), None)
    if prefix is None:
        raise QueryError("NOT_FOUND")
    parsed = parse_observation(method, _API_PREFIX + path[len(prefix):], query, last_event_id)
    if parsed.operation not in {"getRun", "streamRunEvents"}:
        raise QueryError("NOT_FOUND")
    return ObservationRequest(parsed.operation, parsed.identifier, parsed.query, 2 if prefix == LOGICAL_V2_PREFIX else 1)


def parse_observation(method: str, path: str, query: str, last_event_id: str | None) -> ObservationRequest:
    if method != "GET":
        raise QueryError("METHOD_NOT_ALLOWED")
    if not path.startswith(_API_PREFIX + "/"):
        raise QueryError("NOT_FOUND")
    path = path[len(_API_PREFIX):]
    for pattern, operation in _ROUTES:
        match = pattern.fullmatch(path)
        if match is not None:
            break
    else:
        raise QueryError("NOT_FOUND")
    if "%" in query or "+" in query:
        raise QueryError("INVALID_REQUEST")
    try:
        items = parse_qsl(query, keep_blank_values=True, strict_parsing=True, max_num_fields=4)
        decoded: dict[str, Any] = dict(items)
        if len(decoded) != len(items):
            raise ValueError
        for name in _NUMBERS & decoded.keys():
            if not _DECIMAL.fullmatch(decoded[name]):
                raise ValueError
            decoded[name] = int(decoded[name])
        headers = {} if last_event_id is None else {"Last-Event-ID": last_event_id}
        validate_http_request(operation, path_params={"id": match[1]}, query=decoded, headers=headers, version=2)
        if operation == "streamRunEvents":
            decoded["after_seq"] = validate_cursor(match[1], decoded.get("after_seq"), last_event_id)
        elif last_event_id is not None:
            raise ValueError
    except (ValueError, ContractError):
        raise QueryError("INVALID_REQUEST") from None
    return ObservationRequest(operation, match[1], decoded)


def error_response(code: str) -> tuple[int, bytes]:
    code = code if code in _STATUS else "INTERNAL_ERROR"
    status = _STATUS[code]
    body = {"request_id": "request_" + uuid4().hex, "error": {
        "code": code, "message": code, "retryable": status in (409, 429, 503), "details": {}}}
    validate_http_response("getRun", status, body, version=2)
    return status, canonical_json(body).encode()


class ObservationApi:
    def __init__(self, queries: RunReadQueries, *, artifacts_enabled: bool = False, health: HealthCapability | None = None) -> None:
        if type(artifacts_enabled) is not bool:
            raise ValueError("Artifact listing capability must be explicit")
        if artifacts_enabled and health is None:
            raise ValueError("Artifact listing requires the shared health gate")
        self.queries = queries
        self._artifacts_enabled = artifacts_enabled
        self._health = health

    def response(self, request: ObservationRequest) -> bytes:
        if request.operation == "getRun":
            body = self.queries.snapshot(request.identifier, **request.query)
        elif request.operation == "listInputs":
            body = self.queries.inputs(request.identifier, **request.query)
        elif request.operation == "listMessages":
            body = self.queries.messages(request.identifier, **request.query)
        elif request.operation == "listArtifacts":
            if not self._artifacts_enabled:
                raise QueryError("NOT_FOUND")
            try:
                body = self.queries.artifacts(request.identifier, **request.query)
            except QueryError:
                raise
            except (sqlite3.DatabaseError, StorageError):
                assert self._health is not None
                if self._health.snapshot().status != "storage_fault":
                    self._health.storage_fault("ARTIFACT_QUERY_STORAGE_FAILED")
                raise QueryError("SERVICE_UNAVAILABLE") from None
        else:
            raise QueryError("INVALID_REQUEST")
        document = canonical_json(body).encode()
        if len(document) > 4 * 1024 * 1024:
            raise QueryError("PAYLOAD_TOO_LARGE")
        return document

    def event_page(self, request: ObservationRequest, after_seq: int) -> EventPage:
        return self.queries.events(request.identifier, after_seq=after_seq, limit=32)

    @staticmethod
    def event_frame(event: dict[str, Any]) -> bytes:
        # Persisted events are validated before framing; oversized events require
        # snapshot recovery instead of exceeding the desktop decoder's bounds.
        import json
        document = json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        prefix = f"id: {event['run_id']}:{event['seq']}\nevent: {event['type']}\n"
        frame = (prefix + "data: " + document + "\n\n").encode()
        if len(frame) > 1024 * 1024 or len(document.encode()) > 256 * 1024 - 6:
            raise QueryError("PAYLOAD_TOO_LARGE")
        return frame
