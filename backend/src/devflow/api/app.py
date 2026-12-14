"""Standard routing layer for the controlled desktop HTTP transport.

The socket transport remains responsible for authentication, request bounds,
connection lifetime, and response flushing. This module only selects handlers.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route, Router
from starlette.types import Receive, Scope, Send


ApiHandler = Callable[[Request], Awaitable[Response]]


class _AnyMethodRoute(Route):
    """Let the established dispatcher return protocol-specific 405 errors."""

    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)


def create_api_router(handler: ApiHandler) -> Router:
    """Create ordered management routes and a contract-preserving fallback.

    The fallback deliberately delegates unmatched paths to the established
    error mapper, keeping the desktop protocol's JSON 404 and 405 responses.
    """

    return Router(
        routes=[
            _AnyMethodRoute("/desktop/v1/readiness", handler),
            _AnyMethodRoute("/desktop/v1/shutdown", handler),
            _AnyMethodRoute(
                "/desktop/v1/runs/{run_id}/projections/{artifact_id}",
                handler,
            ),
            _AnyMethodRoute("/{path:path}", handler),
        ]
    )
