"""Run control and generation HTTP route dispatch."""

from __future__ import annotations

from dataclasses import dataclass, replace

from starlette.requests import Request

from devflow.api.controls import DesktopControlsApi, is_controls_path
from devflow.api.desktop import DesktopProtocolError
from devflow.api.generation import GenerationApi, is_generation_path


@dataclass(frozen=True, slots=True)
class RunRouteServices:
    controls: DesktopControlsApi | None
    generation: GenerationApi | None
    closing: bool


async def dispatch_run_route(
    request: Request,
    services: RunRouteServices,
) -> tuple[int, bytes] | None:
    """Dispatch controls and generation commands with their existing adapters."""

    api_request = request.scope["state"]["devflow_request"]
    control = is_controls_path(api_request.path) and not (
        api_request.method == "GET" and api_request.path.endswith("/inputs")
    )
    if control:
        if services.controls is None or services.closing:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        return await services.controls.response(
            api_request.method,
            api_request.path,
            api_request.query,
            api_request.authorization,
            api_request.body,
            api_request.last_event_id,
            api_request.idempotency_key,
            api_request.hitl_version,
        )
    if is_generation_path(api_request.path):
        if services.generation is None or services.closing:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        response = services.generation.response(
            api_request.method,
            api_request.path,
            api_request.query,
            api_request.authorization,
            api_request.body,
            api_request.last_event_id,
        )
        request.scope["state"]["devflow_request"] = replace(api_request, body=b"")
        return await response
    return None
