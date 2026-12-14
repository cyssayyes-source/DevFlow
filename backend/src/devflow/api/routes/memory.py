"""Explicit memory management route dispatch."""

from __future__ import annotations

from dataclasses import dataclass

from starlette.requests import Request

from devflow.api.desktop import DesktopProtocolError
from devflow.api.memory import MemoryApi, is_memory_path


@dataclass(frozen=True, slots=True)
class MemoryRouteServices:
    api: MemoryApi | None
    closing: bool


async def dispatch_memory_route(
    request: Request,
    services: MemoryRouteServices,
) -> tuple[int, bytes] | None:
    """Dispatch memory requests through the existing authenticated API adapter."""

    api_request = request.scope["state"]["devflow_request"]
    if not is_memory_path(api_request.path):
        return None
    if services.api is None or services.closing:
        raise DesktopProtocolError("SERVICE_UNAVAILABLE")
    return await services.api.response(
        api_request.method,
        api_request.path,
        api_request.query,
        api_request.authorization,
        api_request.body,
        api_request.last_event_id,
    )
