"""Standard routing layer for the controlled desktop HTTP transport.

The socket transport remains responsible for authentication, request bounds,
connection lifetime, and response flushing. This module only selects handlers.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route, Router


ApiHandler = Callable[[Request], Awaitable[Response]]
Dispatcher = Callable[[Request], Awaitable[tuple[int, bytes] | None]]


class _AnyMethodRoute(Route):
    """Let the established dispatcher return protocol-specific 405 errors."""

    def __init__(self, path: str, endpoint: ApiHandler) -> None:
        super().__init__(path, endpoint)
        # Function endpoints default to GET. Match every verb before the fallback.
        self.methods = None


def create_api_router(
    lifecycle: ApiHandler,
    *,
    runs: Dispatcher,
    memory: Dispatcher,
    skills: Dispatcher,
    local_index: Dispatcher,
    profiles: Dispatcher,
    protection: Dispatcher,
    workspaces: Dispatcher,
) -> Router:
    """Route by domain while preserving the desktop protocol's JSON errors."""

    def endpoint(dispatch: Dispatcher) -> ApiHandler:
        async def handle(request: Request) -> Response:
            result = await dispatch(request)
            if result is None:
                # Domain validators reject unknown versions and malformed resource IDs.
                return await lifecycle(request)
            status, document = result
            return Response(document, status_code=status, media_type="application/json")

        return handle

    routes = [
        _AnyMethodRoute("/desktop/v1/readiness", lifecycle),
        _AnyMethodRoute("/desktop/v1/shutdown", lifecycle),
        _AnyMethodRoute("/desktop/v1/runs/{run_id}/projections/{artifact_id}", lifecycle),
        _AnyMethodRoute("/api/v2/workspaces", endpoint(workspaces)),
        _AnyMethodRoute("/api/v2/sessions", endpoint(workspaces)),
        _AnyMethodRoute("/api/v2/workspaces/{path:path}", endpoint(protection)),
    ]
    for prefix, dispatch in (
        ("/api/v2/runs", runs),
        ("/api/v2/questions", runs),
        ("/api/v2/approvals", runs),
        ("/desktop-generation", runs),
        ("/memory/v1", memory),
        ("/api/v2/skills/sources", skills),
        ("/local-index/v1", local_index),
        ("/desktop-profiles", profiles),
        ("/workspace-validation/v1", workspaces),
        ("/workbench/v1", workspaces),
    ):
        handler = endpoint(dispatch)
        routes.append(_AnyMethodRoute(prefix, handler))
        routes.append(_AnyMethodRoute(prefix + "/{path:path}", handler))
    routes.append(_AnyMethodRoute("/{path:path}", lifecycle))
    return Router(routes=routes, redirect_slashes=False)
