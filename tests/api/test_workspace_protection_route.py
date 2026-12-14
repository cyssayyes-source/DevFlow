"""Contract-preserving dispatch tests for workspace protection endpoints."""

from types import SimpleNamespace
import unittest

from devflow.api.desktop import DesktopProtocolError
from devflow.api.routes.workspace_protection import (
    WorkspaceProtectionRouteServices,
    dispatch_workspace_protection_route,
)


def request(path: str) -> SimpleNamespace:
    api_request = SimpleNamespace(
        method="POST",
        path=path,
        query="",
        authorization="Bearer token",
        body=b"{}",
        last_event_id=None,
        idempotency_key="operation_1",
    )
    return SimpleNamespace(scope={"state": {"devflow_request": api_request}})


class WorkspaceProtectionRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_matching_route_forwards_transport_request_to_api(self):
        class Api:
            def __init__(self):
                self.received = None

            async def response(self, *args):
                self.received = args
                return 200, b"{}"

        api = Api()
        path = "/api/v2/workspaces/workspace_1/checkpoints"
        response = await dispatch_workspace_protection_route(
            request(path), WorkspaceProtectionRouteServices(api=api, closing=False),
        )

        self.assertEqual(response, (200, b"{}"))
        self.assertEqual(api.received, (
            "POST", path, "", "Bearer token", b"{}", None, "operation_1",
        ))

    async def test_unmatched_path_falls_through(self):
        response = await dispatch_workspace_protection_route(
            request("/api/v2/workspaces/workspace_1"),
            WorkspaceProtectionRouteServices(api=None, closing=False),
        )

        self.assertIsNone(response)

    async def test_unavailable_service_preserves_protocol_error(self):
        for services in (
            WorkspaceProtectionRouteServices(api=None, closing=False),
            WorkspaceProtectionRouteServices(api=object(), closing=True),
        ):
            with self.assertRaises(DesktopProtocolError) as raised:
                await dispatch_workspace_protection_route(
                    request("/api/v2/workspaces/workspace_1/checkpoints"), services,
                )
            self.assertEqual(raised.exception.code, "SERVICE_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
