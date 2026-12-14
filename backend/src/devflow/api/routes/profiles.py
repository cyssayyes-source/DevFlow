"""Desktop profile management route dispatch."""

from __future__ import annotations

from dataclasses import dataclass

from starlette.requests import Request

from devflow.api.desktop import DesktopProtocolError
from devflow.api.profiles import DesktopProfilesApi, is_profiles_path


@dataclass(frozen=True, slots=True)
class ProfileRouteServices:
    profiles: DesktopProfilesApi | None
    closing: bool


async def dispatch_profile_route(
    request: Request,
    services: ProfileRouteServices,
) -> tuple[int, bytes] | None:
    """Dispatch profile requests through the existing versioned API adapter."""

    api_request = request.scope["state"]["devflow_request"]
    if not is_profiles_path(api_request.path):
        return None
    if services.profiles is None or services.closing:
        raise DesktopProtocolError("SERVICE_UNAVAILABLE")
    return await services.profiles.response(
        api_request.method,
        api_request.path,
        api_request.query,
        api_request.authorization,
        api_request.body,
        api_request.last_event_id,
    )
