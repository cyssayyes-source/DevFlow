"""Bounded single-request HTTP/1.1 transport for the trusted desktop channel."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from http import HTTPStatus
import re
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from contracts.desktop_v1 import desktop_to_json
from contracts.validation import ContractError
from contracts.workspace_validation_v1 import MAX_REQUEST_BYTES as VALIDATION_SETTINGS_LIMIT
from devflow.api.content import ProjectionContentService
from devflow.api.controls import DesktopControlsApi, controls_error, is_controls_path
from devflow.api.desktop import DesktopProtocolError, DesktopSession
from devflow.api.generation import GenerationApi, generation_error, is_generation_path
from devflow.api.logical_observation import LogicalObservationApi
from devflow.api.local_index import LocalIndexApi, is_local_index_path, local_index_error
from devflow.api.memory import MAX_REQUEST_BYTES as MEMORY_REQUEST_LIMIT, MemoryApi, is_memory_path, memory_error
from devflow.api.observation import ObservationApi, error_response, is_observation_path, parse_observation
from devflow.api.observation import is_logical_observation_path, parse_logical_observation
from devflow.api.profiles import DesktopProfilesApi, is_profiles_path, profiles_error
from devflow.api.workspace_validation import WorkspaceValidationApi, is_workspace_validation_path, workspace_validation_error
from devflow.api.workspace_protection import WorkspaceProtectionApi, is_workspace_protection_path, protection_error_response
from devflow.api.skill_sources import SkillSourcesApi, is_skill_sources_path, skill_sources_error
from devflow.api.workbench import WorkbenchApi, is_workbench_path, parse_workbench, workbench_error_code
from devflow.api.app import create_api_router
from devflow.runtime.queries import QueryError
from devflow.runtime.ports.artifacts import ArtifactAccessDenied, ArtifactIntegrityError, ArtifactLimitExceeded
from starlette.requests import Request as StarletteRequest
from starlette.responses import Response as StarletteResponse
from starlette.types import Message, Scope


_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
_PROJECTION = re.compile(r"/desktop/v1/runs/([A-Za-z0-9][A-Za-z0-9_-]{0,127})/projections/([A-Za-z0-9][A-Za-z0-9_-]{0,127})\Z")
_DECIMAL = re.compile(r"(?:0|[1-9][0-9]{0,15})\Z")
_ERRORS = {
    "INVALID_REQUEST": 400, "AUTHENTICATION_REQUIRED": 401,
    "ORIGIN_FORBIDDEN": 403, "NOT_FOUND": 404, "METHOD_NOT_ALLOWED": 405,
    "REQUEST_TIMEOUT": 408, "SHUTDOWN_ALREADY_REQUESTED": 409,
    "SHUTDOWN_NOT_REQUESTED": 409, "PAYLOAD_TOO_LARGE": 413,
    "UNSUPPORTED_MEDIA_TYPE": 415, "HEADERS_TOO_LARGE": 431,
    "INTERNAL_ERROR": 500, "SERVICE_UNAVAILABLE": 503,
}


class _Rejected(Exception):
    def __init__(self, code: str, *, observation: bool = False) -> None:
        self.code = code
        self.observation = observation


@dataclass(frozen=True, slots=True)
class HttpLimits:
    connections: int = 16
    header_bytes: int = 16384
    header_count: int = 48
    body_bytes: int = 16384
    target_bytes: int = 2048
    read_timeout: float = 10.0
    write_timeout: float = 10.0

    def __post_init__(self) -> None:
        for value, lower, upper in ((self.connections, 1, 64), (self.header_bytes, 1024, 65536),
                                    (self.header_count, 4, 100), (self.body_bytes, 256, 16384),
                                    (self.target_bytes, 256, 4096)):
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError("Invalid HTTP capacity")
        for deadline in (self.read_timeout, self.write_timeout):
            if isinstance(deadline, bool) or not 0 < deadline <= 120:
                raise ValueError("Invalid HTTP deadline")


@dataclass(frozen=True, slots=True)
class _Request:
    method: str
    path: str
    query: str
    authorization: str | None = field(repr=False)
    body: bytes = field(repr=False)
    last_event_id: str | None = None
    idempotency_key: str | None = None
    hitl_version: str | None = None


class DesktopHttpServer:
    """Only the composition root constructs this listener and its capabilities.

    Lifecycle callbacks and bounded artifact I/O run on workers. Closing waits
    for those actual workers; cancelling a client cannot retire their work.
    on_safe_response must only signal the owner to stop after the response flush.
    """

    def __init__(self, session: DesktopSession, content: ProjectionContentService | None = None, *,
                 limits: HttpLimits = HttpLimits(), on_safe_response: Callable[[], None] | None = None,
                 observation: ObservationApi | None = None, heartbeat_seconds: float = 15.0,
                 workbench: WorkbenchApi | None = None, generation: GenerationApi | None = None,
                 profiles: DesktopProfilesApi | None = None, controls: DesktopControlsApi | None = None,
                 logical_observation: LogicalObservationApi | None = None,
                 local_index: LocalIndexApi | None = None,
                 workspace_validation: WorkspaceValidationApi | None = None,
                 workspace_protection: WorkspaceProtectionApi | None = None,
                 skill_sources: SkillSourcesApi | None = None,
                 memory: MemoryApi | None = None) -> None:
        if isinstance(heartbeat_seconds, bool) or not 0.05 <= heartbeat_seconds <= 60:
            raise ValueError("Invalid SSE heartbeat interval")
        self._session, self._content, self._limits = session, content, limits
        self._on_safe_response = on_safe_response
        self._server: asyncio.Server | None = None
        self._connections: dict[asyncio.Task[None], asyncio.StreamWriter] = {}
        self._closing = False
        self._safe_notified = False
        self._port: int | None = None
        self._projection_slot = asyncio.Semaphore(1)
        self._api_router = create_api_router(self._api_endpoint)
        self._observation = observation
        if logical_observation is not None and logical_observation.session is not session:
            raise ValueError("Logical observation requires the original HTTP session")
        self._logical_observation = logical_observation
        if local_index is not None and local_index.session is not session:
            raise ValueError("Index management requires the original HTTP session")
        self._local_index = local_index
        if workspace_validation is not None and workspace_validation.session is not session:
            raise ValueError("Validation settings require the original HTTP session")
        self._workspace_validation = workspace_validation
        self._workspace_protection = workspace_protection
        if workspace_protection is not None and workspace_protection.session is not session:
            raise ValueError("Workspace protection requires the original HTTP session")
        self._skill_sources = skill_sources
        if skill_sources is not None and skill_sources.session is not session:
            raise ValueError("Skill source management requires the original HTTP session")
        if memory is not None and memory.session is not session:
            raise ValueError("Memory management requires the original HTTP session")
        self._memory = memory
        self._workbench = workbench
        if generation is not None and generation.session is not session:
            raise ValueError("Generation requires the original HTTP session")
        self._generation = generation
        if profiles is not None and profiles.session is not session:
            raise ValueError("Profiles require the original HTTP session")
        self._profiles = profiles
        if controls is not None and controls.session is not session:
            raise ValueError("Controls require the original HTTP session")
        self._controls = controls
        self._heartbeat_seconds = heartbeat_seconds
        self._streams = 0
        self._close_event = asyncio.Event()

    @property
    def host(self) -> str:
        return "127.0.0.1"

    @property
    def port(self) -> int:
        if self._port is None:
            raise RuntimeError("HTTP listener has not been bound")
        return self._port

    async def start(self) -> DesktopHttpServer:
        if self._server is not None or self._closing:
            raise RuntimeError("HTTP listener cannot be started twice")
        self._server = await asyncio.start_server(self._connected, self.host, 0,
                                                 limit=self._limits.header_bytes)
        self._port = self._server.sockets[0].getsockname()[1]
        return self

    async def close(self) -> None:
        self._closing = True
        self._close_event.set()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        # Abort network waits, but leave dispatched synchronous work tracked.
        for writer in tuple(self._connections.values()):
            writer.close()
        tasks = tuple(self._connections)
        if tasks:
            await asyncio.gather(*(asyncio.shield(task) for task in tasks), return_exceptions=True)
        self._session.revoke()

    def _connected(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self._closing or len(self._connections) >= self._limits.connections:
            writer.close()
            return
        task = asyncio.create_task(self._serve(reader, writer))
        self._connections[task] = writer

        def finished(done: asyncio.Task[None]) -> None:
            self._connections.pop(done, None)
            if not done.cancelled():
                done.exception()

        task.add_done_callback(finished)

    async def _request(self, reader: asyncio.StreamReader) -> _Request:
        try:
            async with asyncio.timeout(self._limits.read_timeout):
                block = await reader.readuntil(b"\r\n\r\n")
        except asyncio.LimitOverrunError:
            raise _Rejected("HEADERS_TOO_LARGE") from None
        except (asyncio.IncompleteReadError, UnicodeError):
            raise _Rejected("INVALID_REQUEST") from None
        if len(block) > self._limits.header_bytes:
            raise _Rejected("HEADERS_TOO_LARGE")
        try:
            lines = block[:-4].decode("ascii").split("\r\n")
        except UnicodeError:
            raise _Rejected("INVALID_REQUEST") from None
        fields = lines[0].split(" ")
        if len(fields) != 3 or fields[2] != "HTTP/1.1" or not re.fullmatch(r"[A-Z]+", fields[0]):
            raise _Rejected("INVALID_REQUEST")
        method, target, _ = fields
        target_parts = urlsplit(target)
        observation = (is_observation_path(target_parts.path) or is_workbench_path(target_parts.path)
                       or is_workspace_protection_path(target_parts.path) or is_skill_sources_path(target_parts.path))
        if (not target.startswith("/") or target.startswith("//") or "#" in target
                or any(ord(value) <= 32 or ord(value) >= 127 for value in target)):
            raise _Rejected("INVALID_REQUEST", observation=observation)
        if len(target) > self._limits.target_bytes:
            raise _Rejected("PAYLOAD_TOO_LARGE", observation=observation)
        if len(lines) - 1 > self._limits.header_count:
            raise _Rejected("HEADERS_TOO_LARGE", observation=observation)
        headers: dict[str, str] = {}
        for line in lines[1:]:
            name, separator, value = line.partition(":")
            if (not separator or not _HEADER_NAME.fullmatch(name)
                    or any(ord(character) < 32 or ord(character) >= 127 for character in value)):
                raise _Rejected("INVALID_REQUEST", observation=observation)
            name = name.lower()
            if name in headers:
                raise _Rejected("INVALID_REQUEST", observation=observation)
            headers[name] = value.strip(" ")
        if headers.get("host") != f"{self.host}:{self.port}":
            raise _Rejected("INVALID_REQUEST", observation=observation)
        if "origin" in headers:
            raise _Rejected("ORIGIN_FORBIDDEN", observation=observation)
        if any(name in headers for name in ("transfer-encoding", "content-encoding", "expect", "upgrade", "trailer")):
            raise _Rejected("INVALID_REQUEST", observation=observation)
        # Session callbacks can hold its lock while observing runtime state.
        # Authentication must not block the event loop behind such a callback.
        try:
            await asyncio.to_thread(self._session.authenticate, headers.get("authorization"))
        except DesktopProtocolError as error:
            raise _Rejected(error.code, observation=observation) from None
        length = headers.get("content-length", "0")
        if not _DECIMAL.fullmatch(length):
            raise _Rejected("INVALID_REQUEST", observation=observation)
        size = int(length)
        body_limit = (VALIDATION_SETTINGS_LIMIT if self._workspace_validation is not None
            and is_workspace_validation_path(target_parts.path) else self._limits.body_bytes)
        if self._memory is not None and is_memory_path(target_parts.path):
            body_limit = MEMORY_REQUEST_LIMIT
        if is_workspace_protection_path(target_parts.path):
            body_limit = 4096
        if is_skill_sources_path(target_parts.path):
            body_limit = 8192
        if size > body_limit:
            raise _Rejected("PAYLOAD_TOO_LARGE", observation=observation)
        if method != "POST" and size:
            raise _Rejected("INVALID_REQUEST", observation=observation)
        if method == "POST" and headers.get("content-type", "").lower() not in (
            "application/json", "application/json; charset=utf-8",
        ):
            raise _Rejected("UNSUPPORTED_MEDIA_TYPE", observation=observation)
        try:
            async with asyncio.timeout(self._limits.read_timeout):
                body = await reader.readexactly(size)
        except asyncio.IncompleteReadError:
            raise _Rejected("INVALID_REQUEST", observation=observation) from None
        except TimeoutError:
            raise _Rejected("REQUEST_TIMEOUT", observation=observation) from None
        return _Request(method, target_parts.path, target_parts.query, headers.get("authorization"), body,
                        headers.get("last-event-id"), headers.get("idempotency-key"), headers.get("x-devflow-hitl-version"))

    def _dispatch(self, request: _Request) -> tuple[str, dict[str, Any]]:
        self._session.authenticate(request.authorization)
        if request.path == "/desktop/v1/readiness":
            if request.method != "GET":
                raise _Rejected("METHOD_NOT_ALLOWED")
            if request.query:
                raise _Rejected("INVALID_REQUEST")
            return "Readiness", self._session.readiness(request.authorization)
        if request.path == "/desktop/v1/shutdown":
            if request.query:
                raise _Rejected("INVALID_REQUEST")
            if request.method == "POST":
                return "ShutdownStatus", self._session.request_shutdown(request.authorization, request.body)
            if request.method == "GET":
                return "ShutdownStatus", self._session.shutdown_status(request.authorization)
            raise _Rejected("METHOD_NOT_ALLOWED")
        projection = _PROJECTION.fullmatch(request.path)
        if projection is None:
            raise _Rejected("NOT_FOUND")
        if request.method != "GET":
            raise _Rejected("METHOD_NOT_ALLOWED")
        # These fields have no escaped representation; reject query aliases.
        if "%" in request.query or "+" in request.query:
            raise _Rejected("INVALID_REQUEST")
        items = parse_qsl(request.query, keep_blank_values=True, strict_parsing=True, max_num_fields=3)
        query = dict(items)
        if len(items) != 3 or set(query) != {"sha256", "offset", "limit"}:
            raise _Rejected("INVALID_REQUEST")
        if not _DECIMAL.fullmatch(query["offset"]) or not _DECIMAL.fullmatch(query["limit"]):
            raise _Rejected("INVALID_REQUEST")
        if self._content is None:
            raise _Rejected("SERVICE_UNAVAILABLE")
        return "ProjectionPage", self._content.read(request.authorization, {
            "run_id": projection[1], "artifact_id": projection[2], "sha256": query["sha256"],
            "offset": int(query["offset"]), "limit": int(query["limit"]),
        })

    async def _api_endpoint(self, request: StarletteRequest) -> StarletteResponse:
        api_request = request.scope["state"]["devflow_request"]
        control = is_controls_path(api_request.path) and not (
            api_request.method == "GET" and api_request.path.endswith("/inputs")
        )
        if control:
            if self._controls is None or self._closing:
                raise DesktopProtocolError("SERVICE_UNAVAILABLE")
            status, document = await self._controls.response(
                api_request.method,
                api_request.path,
                api_request.query,
                api_request.authorization,
                api_request.body,
                api_request.last_event_id,
                api_request.idempotency_key,
                api_request.hitl_version,
            )
        elif is_workspace_protection_path(api_request.path):
            if self._workspace_protection is None or self._closing:
                raise DesktopProtocolError("SERVICE_UNAVAILABLE")
            status, document = await self._workspace_protection.response(
                api_request.method,
                api_request.path,
                api_request.query,
                api_request.authorization,
                api_request.body,
                api_request.last_event_id,
                api_request.idempotency_key,
            )
        elif is_skill_sources_path(api_request.path):
            if self._skill_sources is None or self._closing:
                raise DesktopProtocolError("SERVICE_UNAVAILABLE")
            status, document = await self._skill_sources.response(
                api_request.method,
                api_request.path,
                api_request.query,
                api_request.authorization,
                api_request.body,
                api_request.last_event_id,
            )
        elif is_workspace_validation_path(api_request.path):
            if self._workspace_validation is None or self._closing:
                raise DesktopProtocolError("SERVICE_UNAVAILABLE")
            status, document = await self._workspace_validation.response(
                api_request.method,
                api_request.path,
                api_request.query,
                api_request.authorization,
                api_request.body,
                api_request.last_event_id,
            )
        elif is_memory_path(api_request.path):
            if self._memory is None or self._closing:
                raise DesktopProtocolError("SERVICE_UNAVAILABLE")
            status, document = await self._memory.response(
                api_request.method,
                api_request.path,
                api_request.query,
                api_request.authorization,
                api_request.body,
                api_request.last_event_id,
            )
        elif is_local_index_path(api_request.path):
            if self._local_index is None or self._closing:
                raise DesktopProtocolError("SERVICE_UNAVAILABLE")
            status, document = await self._local_index.response(
                api_request.method,
                api_request.path,
                api_request.query,
                api_request.authorization,
                api_request.body,
                api_request.last_event_id,
            )
        elif is_profiles_path(api_request.path):
            if self._profiles is None or self._closing:
                raise DesktopProtocolError("SERVICE_UNAVAILABLE")
            status, document = await self._profiles.response(
                api_request.method,
                api_request.path,
                api_request.query,
                api_request.authorization,
                api_request.body,
                api_request.last_event_id,
            )
        elif is_generation_path(api_request.path):
            if self._generation is None or self._closing:
                raise DesktopProtocolError("SERVICE_UNAVAILABLE")
            generation_response = self._generation.response(
                api_request.method,
                api_request.path,
                api_request.query,
                api_request.authorization,
                api_request.body,
                api_request.last_event_id,
            )
            request.scope["state"]["devflow_request"] = replace(api_request, body=b"")
            status, document = await generation_response
        elif is_workbench_path(api_request.path):
            if self._workbench is None or self._closing:
                raise QueryError("SERVICE_UNAVAILABLE")
            parsed = parse_workbench(
                api_request.method,
                api_request.path,
                api_request.query,
                api_request.body,
                api_request.last_event_id,
            )
            status, document = await asyncio.to_thread(self._workbench.response, parsed)
        else:
            kind, result = await asyncio.to_thread(self._dispatch, api_request)
            status, document = 200, desktop_to_json(kind, result)
            request.scope["state"]["devflow_safe_response"] = (
                kind == "ShutdownStatus" and result["safe_to_exit"] is True
            )
        return StarletteResponse(document, status_code=status, media_type="application/json")

    async def _route_api(self, request: _Request) -> tuple[int, bytes, bool]:
        """Adapt one bounded transport request to the Starlette ASGI router."""

        state: dict[str, Any] = {"devflow_request": request}
        scope: Scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": request.method,
            "scheme": "http",
            "path": request.path,
            "raw_path": request.path.encode("ascii"),
            "query_string": request.query.encode("ascii"),
            "root_path": "",
            "headers": [
                (b"authorization", request.authorization.encode("ascii"))
            ] if request.authorization is not None else [],
            "client": ("127.0.0.1", 0),
            "server": (self.host, self.port),
            "state": state,
        }
        received = False
        response_status = 500
        response_body = b""

        async def receive() -> Message:
            nonlocal received
            if received:
                return {"type": "http.disconnect"}
            received = True
            return {"type": "http.request", "body": request.body, "more_body": False}

        async def send(message: Message) -> None:
            nonlocal response_status, response_body
            if message["type"] == "http.response.start":
                response_status = message["status"]
            elif message["type"] == "http.response.body":
                response_body = message["body"]

        await self._api_router(scope, receive, send)
        return response_status, response_body, state.get("devflow_safe_response", False)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        safe = False
        request: _Request | None = None
        try:
            try:
                request = await self._request(reader)
                control = is_controls_path(request.path) and not (
                    request.method == "GET" and request.path.endswith("/inputs")
                )
                routed_api_path = (
                    control
                    or is_workspace_protection_path(request.path)
                    or is_skill_sources_path(request.path)
                    or is_workspace_validation_path(request.path)
                    or is_memory_path(request.path)
                    or is_local_index_path(request.path)
                    or is_profiles_path(request.path)
                    or is_generation_path(request.path)
                    or is_workbench_path(request.path)
                )
                if is_observation_path(request.path) and not routed_api_path:
                    await self._observe(request, writer)
                    return
                if self._closing:
                    raise _Rejected("SERVICE_UNAVAILABLE")
                routed_request = request
                if is_generation_path(request.path):
                    # Keep the transport frame from retaining secret request data
                    # while generation services perform asynchronous work.
                    request = replace(request, body=b"")
                if _PROJECTION.fullmatch(request.path):
                    # The artifact reader verifies a whole bounded file. Serialize
                    # these larger reads without delaying lifecycle observations.
                    async with self._projection_slot:
                        if self._closing:
                            raise _Rejected("SERVICE_UNAVAILABLE")
                        status, document, safe = await self._route_api(routed_request)
                else:
                    status, document, safe = await self._route_api(routed_request)
            except Exception as error:
                if request is not None and is_controls_path(request.path) and request.method != "GET":
                    status, document = controls_error(error)
                elif request is not None and is_workspace_validation_path(request.path):
                    status, document = workspace_validation_error(error)
                elif request is not None and is_workspace_protection_path(request.path):
                    status, document = protection_error_response(error)
                elif request is not None and is_skill_sources_path(request.path):
                    status, document = skill_sources_error(error)
                elif request is not None and is_memory_path(request.path):
                    status, document = memory_error(error)
                elif request is not None and is_local_index_path(request.path):
                    status, document = local_index_error(error)
                elif request is not None and is_profiles_path(request.path):
                    status, document = profiles_error(error)
                elif request is not None and is_generation_path(request.path):
                    status, document = generation_error(error)
                elif request is not None and is_workbench_path(request.path):
                    status, document = error_response(error.code if isinstance(error, _Rejected)
                                                      else workbench_error_code(error))
                elif ((request is not None and is_observation_path(request.path))
                        or isinstance(error, _Rejected) and error.observation):
                    status, document = error_response(error.code if isinstance(error, (QueryError, _Rejected))
                                                      else self._error_code(error))
                else:
                    code = self._error_code(error)
                    status = _ERRORS[code]
                    document = desktop_to_json("Error", {"protocol_version": 1, "error_code": code})
            header = (f"HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\n"
                      "Content-Type: application/json\r\nCache-Control: no-store\r\n"
                      "X-Content-Type-Options: nosniff\r\nConnection: close\r\n"
                      f"Content-Length: {len(document)}\r\n\r\n").encode("ascii")
            writer.write(header + document)
            async with asyncio.timeout(self._limits.write_timeout):
                await writer.drain()
            if safe and not self._safe_notified:
                self._safe_notified = True
                if self._on_safe_response is not None:
                    self._on_safe_response()
        except (ConnectionError, OSError, TimeoutError):
            pass
        finally:
            writer.close()
            try:
                async with asyncio.timeout(self._limits.write_timeout):
                    await writer.wait_closed()
            except (ConnectionError, OSError, TimeoutError):
                pass

    async def _observe(self, request: _Request, writer: asyncio.StreamWriter) -> None:
        logical = is_logical_observation_path(request.path)
        api = self._logical_observation if logical else self._observation
        if api is None or self._closing:
            raise QueryError("SERVICE_UNAVAILABLE")
        parse = parse_logical_observation if logical else parse_observation
        parsed = parse(request.method, request.path, request.query, request.last_event_id)
        if parsed.operation != "streamRunEvents":
            document = await asyncio.to_thread(api.response, parsed)
            writer.write(("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nCache-Control: no-store\r\n"
                          "X-Content-Type-Options: nosniff\r\nConnection: close\r\n"
                          f"Content-Length: {len(document)}\r\n\r\n").encode() + document)
            async with asyncio.timeout(self._limits.write_timeout):
                await writer.drain()
            return
        # Reserve capacity before awaiting the first page; leave lifecycle slots.
        if self._streams >= max(1, self._limits.connections // 2):
            raise QueryError("STREAM_CAPACITY_EXCEEDED")
        self._streams += 1
        try:
            after = parsed.query["after_seq"]
            page = await asyncio.to_thread(api.event_page, parsed, after)
            frames = [api.event_frame(event) for event in page.events]
            heartbeat_at = asyncio.get_running_loop().time()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\n"
                         b"X-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n")
            try:
                while not self._closing:
                    await asyncio.to_thread(self._session.authenticate, request.authorization)
                    for frame in frames:
                        writer.write(frame)
                        async with asyncio.timeout(self._limits.write_timeout):
                            await writer.drain()
                    if page.events:
                        after = page.events[-1]["seq"]
                    if after >= page.last_event_seq:
                        now = asyncio.get_running_loop().time()
                        if now >= heartbeat_at:
                            writer.write(b": heartbeat\n\n")
                            async with asyncio.timeout(self._limits.write_timeout):
                                await writer.drain()
                            heartbeat_at = now + self._heartbeat_seconds
                        try:
                            await asyncio.wait_for(self._close_event.wait(), min(0.25, self._heartbeat_seconds))
                        except TimeoutError:
                            pass
                        if self._closing:
                            break
                    page = await asyncio.to_thread(api.event_page, parsed, after)
                    frames = [api.event_frame(event) for event in page.events]
            except Exception:
                # Once headers are sent, failure ends this stream; never inject a
                # second HTTP response or manufacture a durable completion event.
                return
        finally:
            self._streams -= 1

    @staticmethod
    def _error_code(error: Exception) -> str:
        if isinstance(error, _Rejected):
            return error.code
        if isinstance(error, DesktopProtocolError):
            return error.code if error.code in _ERRORS else "SERVICE_UNAVAILABLE"
        if isinstance(error, TimeoutError):
            return "REQUEST_TIMEOUT"
        if isinstance(error, ArtifactAccessDenied):
            return "NOT_FOUND"
        if isinstance(error, ArtifactLimitExceeded):
            return "PAYLOAD_TOO_LARGE"
        if isinstance(error, ArtifactIntegrityError):
            return "SERVICE_UNAVAILABLE"
        if isinstance(error, (ContractError, ValueError)):
            return "INVALID_REQUEST"
        return "INTERNAL_ERROR"
