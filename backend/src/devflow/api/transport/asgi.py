"""Small ASGI adapter between the bounded desktop request and Starlette."""

from __future__ import annotations

from typing import Any, Protocol

from starlette.routing import Router
from starlette.types import Message, Scope


class BoundedRequest(Protocol):
    @property
    def method(self) -> str: ...

    @property
    def path(self) -> str: ...

    @property
    def query(self) -> str: ...

    @property
    def body(self) -> bytes: ...

    @property
    def authorization(self) -> str | None: ...


async def route_bounded_request(
    router: Router,
    request: BoundedRequest,
    *,
    host: str,
    port: int,
) -> tuple[int, bytes, bool]:
    """Run one already-validated request through the ASGI router."""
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
        "headers": [(b"authorization", request.authorization.encode("ascii"))]
        if request.authorization is not None else [],
        "client": ("127.0.0.1", 0),
        "server": (host, port),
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

    await router(scope, receive, send)
    return response_status, response_body, bool(state.get("devflow_safe_response", False))
