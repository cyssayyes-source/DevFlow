"""Exercise domain selection without starting desktop services or a listener."""

import unittest
from unittest.mock import AsyncMock

from starlette.responses import Response

from devflow.api.app import create_api_router


class RouterTests(unittest.IsolatedAsyncioTestCase):
    async def test_exactly_one_domain_receives_each_request(self):
        cases = {
            "runs": ("/api/v2/runs/r/cancel", "/api/v2/questions/q/answer",
                     "/api/v2/approvals/a/decision", "/desktop-generation/v3/prepare"),
            "memory": ("/memory/v1", "/memory/v1/list"),
            "skills": ("/api/v2/skills/sources", "/api/v2/skills/sources/register"),
            "local_index": ("/local-index/v1/list",),
            "profiles": ("/desktop-profiles/v4/get",),
            "protection": ("/api/v2/workspaces/w/checkpoints/c/rollback",),
            "workspaces": ("/api/v2/workspaces", "/api/v2/sessions",
                           "/workspace-validation/v1/get", "/workbench/v1"),
        }
        handlers = {key: AsyncMock(return_value=(409, b"{}")) for key in cases}
        lifecycle = AsyncMock(return_value=Response(status_code=404))
        router = create_api_router(lifecycle, **handlers)
        for key, paths in cases.items():
            for path in paths:
                for method in ("GET", "POST", "DELETE"):
                    with self.subTest(path=path, method=method):
                        send = AsyncMock()
                        await router({"type": "http", "path": path, "method": method}, AsyncMock(), send)
                        handlers[key].assert_awaited_once()
                        self.assertEqual(send.await_args_list[0].args[0]["status"], 409)
                        handlers[key].reset_mock()
        lifecycle.assert_not_awaited()
        for handler in handlers.values():
            handler.assert_not_awaited()

    async def test_unknown_operation_preserves_protocol_fallback(self):
        handler = AsyncMock(return_value=None)
        lifecycle = AsyncMock(return_value=Response(b"unknown", status_code=404))
        router = create_api_router(lifecycle, runs=handler, memory=handler, skills=handler,
                                   local_index=handler, profiles=handler, protection=handler,
                                   workspaces=handler)
        send = AsyncMock()
        await router({"type": "http", "path": "/desktop-generation/v99", "method": "POST"},
                     AsyncMock(), send)
        handler.assert_awaited_once()
        lifecycle.assert_awaited_once()
        self.assertEqual(send.await_args_list[-1].args[0]["body"], b"unknown")
