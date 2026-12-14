"""Desktop lifecycle and projection content route dispatch."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import re
from urllib.parse import parse_qsl

from contracts.desktop_v1 import desktop_to_json
from starlette.requests import Request

from devflow.api.content import ProjectionContentService
from devflow.api.desktop import DesktopProtocolError, DesktopSession


_PROJECTION = re.compile(
    r"/desktop/v1/runs/([A-Za-z0-9][A-Za-z0-9_-]{0,127})/projections/"
    r"([A-Za-z0-9][A-Za-z0-9_-]{0,127})\Z"
)
_DECIMAL = re.compile(r"(?:0|[1-9][0-9]{0,15})\Z")


@dataclass(frozen=True, slots=True)
class LifecycleRouteResult:
    status: int
    document: bytes
    safe_to_exit: bool = False


def is_projection_path(path: str) -> bool:
    return _PROJECTION.fullmatch(path) is not None


def _dispatch_lifecycle_request(
    request: Request,
    session: DesktopSession,
    content: ProjectionContentService | None,
) -> LifecycleRouteResult:
    api_request = request.scope["state"]["devflow_request"]
    session.authenticate(api_request.authorization)
    if api_request.path == "/desktop/v1/readiness":
        if api_request.method != "GET":
            raise DesktopProtocolError("METHOD_NOT_ALLOWED")
        if api_request.query:
            raise DesktopProtocolError("INVALID_REQUEST")
        result = session.readiness(api_request.authorization)
        return LifecycleRouteResult(200, desktop_to_json("Readiness", result))
    if api_request.path == "/desktop/v1/shutdown":
        if api_request.query:
            raise DesktopProtocolError("INVALID_REQUEST")
        if api_request.method == "POST":
            result = session.request_shutdown(api_request.authorization, api_request.body)
        elif api_request.method == "GET":
            result = session.shutdown_status(api_request.authorization)
        else:
            raise DesktopProtocolError("METHOD_NOT_ALLOWED")
        safe = result["safe_to_exit"] is True
        return LifecycleRouteResult(200, desktop_to_json("ShutdownStatus", result), safe)

    projection = _PROJECTION.fullmatch(api_request.path)
    if projection is None:
        raise DesktopProtocolError("NOT_FOUND")
    if api_request.method != "GET":
        raise DesktopProtocolError("METHOD_NOT_ALLOWED")
    if "%" in api_request.query or "+" in api_request.query:
        raise DesktopProtocolError("INVALID_REQUEST")
    try:
        items = parse_qsl(api_request.query, keep_blank_values=True, strict_parsing=True, max_num_fields=3)
    except ValueError:
        raise DesktopProtocolError("INVALID_REQUEST") from None
    query = dict(items)
    if len(items) != 3 or set(query) != {"sha256", "offset", "limit"}:
        raise DesktopProtocolError("INVALID_REQUEST")
    if not _DECIMAL.fullmatch(query["offset"]) or not _DECIMAL.fullmatch(query["limit"]):
        raise DesktopProtocolError("INVALID_REQUEST")
    if content is None:
        raise DesktopProtocolError("SERVICE_UNAVAILABLE")
    result = content.read(api_request.authorization, {
        "run_id": projection[1],
        "artifact_id": projection[2],
        "sha256": query["sha256"],
        "offset": int(query["offset"]),
        "limit": int(query["limit"]),
    })
    return LifecycleRouteResult(200, desktop_to_json("ProjectionPage", result))


async def dispatch_lifecycle_route(
    request: Request,
    session: DesktopSession,
    content: ProjectionContentService | None,
) -> LifecycleRouteResult:
    """Run bounded synchronous lifecycle and content reads on a worker thread."""

    return await asyncio.to_thread(_dispatch_lifecycle_request, request, session, content)
