"""Workspace checkpoint routes over the explicit rollback API."""

from __future__ import annotations

from dataclasses import dataclass

from starlette.requests import Request

from devflow.api.desktop import DesktopProtocolError
from devflow.api.workspace_protection import WorkspaceProtectionApi, is_workspace_protection_path


@dataclass(frozen=True, slots=True)
class WorkspaceProtectionRouteServices:
    api: WorkspaceProtectionApi | None
    closing: bool


async def dispatch_workspace_protection_route(
    request: Request,
    services: WorkspaceProtectionRouteServices,
) -> tuple[int, bytes] | None:
    api_request = request.scope["state"]["devflow_request"]
    if not is_workspace_protection_path(api_request.path):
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
        api_request.idempotency_key,
    )
