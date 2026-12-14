"""Workspace and workbench HTTP route dispatch."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from starlette.requests import Request

from devflow.api.desktop import DesktopProtocolError
from devflow.api.workbench import WorkbenchApi, is_workbench_path, parse_workbench
from devflow.api.workspace_protection import WorkspaceProtectionApi, is_workspace_protection_path
from devflow.api.workspace_validation import WorkspaceValidationApi, is_workspace_validation_path
from devflow.runtime.queries import QueryError


@dataclass(frozen=True, slots=True)
class WorkspaceRouteServices:
    workbench: WorkbenchApi | None
    validation: WorkspaceValidationApi | None
    protection: WorkspaceProtectionApi | None
    closing: bool


async def dispatch_workspace_route(
    request: Request,
    services: WorkspaceRouteServices,
) -> tuple[int, bytes] | None:
    """Dispatch workspace-related API requests, preserving service contracts."""

    api_request = request.scope["state"]["devflow_request"]
    if is_workspace_protection_path(api_request.path):
        if services.protection is None or services.closing:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        return await services.protection.response(
            api_request.method,
            api_request.path,
            api_request.query,
            api_request.authorization,
            api_request.body,
            api_request.last_event_id,
            api_request.idempotency_key,
        )
    if is_workspace_validation_path(api_request.path):
        if services.validation is None or services.closing:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        return await services.validation.response(
            api_request.method,
            api_request.path,
            api_request.query,
            api_request.authorization,
            api_request.body,
            api_request.last_event_id,
        )
    if is_workbench_path(api_request.path):
        if services.workbench is None or services.closing:
            raise QueryError("SERVICE_UNAVAILABLE")
        parsed = parse_workbench(
            api_request.method,
            api_request.path,
            api_request.query,
            api_request.body,
            api_request.last_event_id,
        )
        return await asyncio.to_thread(services.workbench.response, parsed)
    return None
