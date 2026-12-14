"""Skill source management route dispatch."""

from __future__ import annotations

from dataclasses import dataclass

from starlette.requests import Request

from devflow.api.desktop import DesktopProtocolError
from devflow.api.skill_sources import SkillSourcesApi, is_skill_sources_path


@dataclass(frozen=True, slots=True)
class SkillRouteServices:
    sources: SkillSourcesApi | None
    closing: bool


async def dispatch_skill_route(
    request: Request,
    services: SkillRouteServices,
) -> tuple[int, bytes] | None:
    """Dispatch skill-source requests through the existing API adapter."""

    api_request = request.scope["state"]["devflow_request"]
    if not is_skill_sources_path(api_request.path):
        return None
    if services.sources is None or services.closing:
        raise DesktopProtocolError("SERVICE_UNAVAILABLE")
    return await services.sources.response(
        api_request.method,
        api_request.path,
        api_request.query,
        api_request.authorization,
        api_request.body,
        api_request.last_event_id,
    )
