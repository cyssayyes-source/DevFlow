"""Contract-preserving dispatch tests for workspace protection endpoints."""

from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

from devflow.api.desktop import DesktopProtocolError
from devflow.api.workspace_protection import WorkspaceProtectionApi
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
    async def test_task_filter_and_explicit_cleanup_use_authenticated_session(self):
        session, service = MagicMock(), MagicMock()
        session.runtime.database = service.transactions
        session.readiness.return_value = {"admission_open": True}
        service.list_checkpoints.return_value = {"tasks": []}
        service.retention.cleanup.return_value = {"status": "completed"}
        api = WorkspaceProtectionApi(session, service)
        path = "/api/v2/workspaces/project/checkpoints"
        await api.response("GET", path, "run_id=run_1", "Bearer token", b"", None, None)
        service.list_checkpoints.assert_called_once_with("project", "run_1")
        for query in ("run_id=a&run_id=b", "run_id=%20", "other=1"):
            with self.assertRaises(DesktopProtocolError):
                await api.response("GET", path, query, "Bearer token", b"", None, None)
        for query, key in (("run_id=a", "cleanup"), ("", None)):
            with self.assertRaises(DesktopProtocolError):
                await api.response("POST", path + "/cleanup", query, "Bearer token",
                                   b'{"root_identity":"1:2"}', None, key)
        service.retention.cleanup.assert_not_called()
        response = await api.response("POST", path + "/cleanup", "", "Bearer token",
                                      b'{"root_identity":"1:2"}', None, "cleanup")
        self.assertEqual(response, (200, b'{"status":"completed"}'))
        service.retention.cleanup.assert_called_once_with("project", "1:2", "cleanup")
        session.authenticate.assert_called_with("Bearer token")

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
