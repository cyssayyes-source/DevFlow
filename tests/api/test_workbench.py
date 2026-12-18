import asyncio
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from contracts.api import validate_http_response
from contracts.desktop_v1 import desktop_to_json
from contracts.workbench_v1 import workbench_from_json
from devflow.api.desktop import DesktopSession
from devflow.api.server import DesktopHttpServer
from devflow.api.workbench import WorkbenchApi
from devflow.conversations.service import ConversationService
from tests.support.workbench_queries import workbench_queries
from tests.support.workspace_registration import workspace_registration_service
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.database import SqliteUnitOfWork
from devflow.runtime.health import HealthGate
from devflow.application.common.errors import AdmissionDenied
from devflow.workspaces.models import FileIdentity
from devflow.workspaces.models import WorkspaceRoot
from tests.api.test_desktop import HEADER, TOKEN, VERSIONS, Runtime, startup


class WorkbenchHttpTests(unittest.IsolatedAsyncioTestCase):
    def compose_api(self, database, observe):
        return WorkbenchApi(
            workspaces=workspace_registration_service(database, observe_root=observe, health=self.health),
            conversations=ConversationService(database, health=self.health),
            queries=workbench_queries(database, health=self.health),
        )

    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.database = SqliteDatabase(Path(self.directory.name) / "business.sqlite3")
        self.database.initialize()
        self.health = HealthGate()
        self.health.finish_reconcile(self.health.snapshot().revision)
        self.observations = []
        self.observer = lambda root: WorkspaceRoot(root, FileIdentity(1, len(root)))
        def observe(root):
            self.observations.append(root)
            return self.observer(root)
        self.api = self.compose_api(self.database, observe)
        session = DesktopSession(self.health, Runtime(self.health), versions=VERSIONS,
                                 capabilities=("run.control", "workbench.read", "workbench.create"))
        self.server = await DesktopHttpServer(session, workbench=self.api).start()
        self.addAsyncCleanup(self.server.close)
        session.accept_startup(desktop_to_json("StartupRequest", startup()),
                               host=self.server.host, port=self.server.port)

    async def request(self, path, *, method="GET", body=None, raw=None, headers=(), authenticated=True):
        payload = raw if raw is not None else b"" if body is None else json.dumps(body).encode()
        lines = [f"{method} {path} HTTP/1.1", f"Host: {self.server.host}:{self.server.port}",
                 f"Content-Length: {len(payload)}"]
        if method == "POST":
            lines.append("Content-Type: application/json")
        if authenticated:
            lines.append("Authorization: " + HEADER)
        lines.extend(headers)
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port)
        try:
            writer.write(("\r\n".join(lines) + "\r\n\r\n").encode() + payload)
            await writer.drain()
            response = await asyncio.wait_for(reader.read(), 10)
        finally:
            writer.close()
            await writer.wait_closed()
        head, document = response.split(b"\r\n\r\n", 1)
        self.assertIn(b"Cache-Control: no-store", head)
        self.assertNotIn(TOKEN.encode(), response)
        return int(head.split()[1]), json.loads(document)

    def rows(self):
        with self.database.snapshot() as connection:
            return tuple(tuple(connection.execute(f"SELECT * FROM {name}"))
                         for name in ("workspaces", "sessions", "runs"))

    async def create_workspace(self):
        status, workspace = await self.request("/api/v2/workspaces", method="POST",
                                              body={"name": "Project", "root": "C:/project"})
        self.assertEqual(status, 201, workspace)
        return workspace

    async def test_persistent_creation_and_discovery_without_execution(self):
        workspace = await self.create_workspace()
        validate_http_response("createWorkspace", 201, workspace, version=2)
        status, session = await self.request("/api/v2/sessions", method="POST",
            body={"workspace_id": workspace["id"], "title": "Repair"})
        self.assertEqual(status, 201, session)
        validate_http_response("createSession", 201, session, version=2)
        self.assertIsNone(session["current_run"])
        status, page = await self.request("/workbench/v1/workspaces?limit=1")
        self.assertEqual(status, 200)
        self.assertEqual(workbench_from_json("WorkspacePage", json.dumps(page).encode())["items"], [workspace])
        status, page = await self.request("/api/v2/sessions?limit=1")
        self.assertEqual(status, 200)
        self.assertEqual(page["items"], [session])
        self.server._workbench = self.compose_api(SqliteDatabase(self.database.path), self.observer)
        self.assertEqual((await self.request("/api/v2/sessions"))[1]["items"], [session])
        self.assertEqual(len(self.rows()[2]), 0)

    async def test_auth_origin_and_strict_contracts_precede_filesystem_or_writes(self):
        command = {"name": "Project", "root": "C:/project"}
        for kwargs, status in (({"authenticated": False}, 401), ({"headers": ("Origin: null",)}, 403)):
            actual, _ = await self.request("/api/v2/workspaces", method="POST", body=command, **kwargs)
            self.assertEqual(actual, status)
        for raw in (b'{"name":"A","name":"B","root":"C:/project"}', b'{}', b'"\xff"',
                    b'{"name":"x","root":"C:/project","extra":true}'):
            self.assertEqual((await self.request("/api/v2/workspaces", method="POST", raw=raw))[0], 422)
        for path in ("/workbench/v1/workspaces?limit=1.0", "/workbench/v1/workspaces?limit=0",
                     "/api/v2/sessions?cursor=a&cursor=b", "/api/v2/sessions?workspace_id=w",
                     "/workbench/v1/workspaces?limit=%31", "/api/v2/sessions?limit=101"):
            self.assertEqual((await self.request(path))[0], 422, path)
        self.assertEqual((await self.request("/workbench/v1/workspaces", headers=("Last-Event-ID: x:1",)))[0], 422)
        self.assertEqual((await self.request("/api/v2/workspaces"))[0], 405)
        self.assertEqual(self.observations, [])
        self.assertEqual(self.rows(), ((), (), ()))

    async def test_conflicts_missing_workspace_and_closed_admission_have_no_extra_facts(self):
        await self.create_workspace()
        before = self.rows()
        status, error = await self.request("/api/v2/workspaces", method="POST",
                                          body={"name": "Again", "root": "C:/project"})
        self.assertEqual((status, error["error"]["code"]), (409, "WORKSPACE_CONFLICT"))
        self.assertEqual((await self.request("/api/v2/sessions", method="POST",
            body={"workspace_id": "missing", "title": "Repair"}))[0], 404)
        for mode in ("hold", "maintenance", "fault"):
            if mode == "hold":
                with self.health.lifecycle.hold_ingress():
                    status, error = await self.request("/api/v2/sessions", method="POST",
                        body={"workspace_id": "missing", "title": "Repair"})
                self.assertEqual(error["error"]["code"], "LIFECYCLE_INGRESS_CLOSED")
            else:
                if mode == "maintenance":
                    self.health.hold("test")
                else:
                    self.health.release("test")
                    self.health.storage_fault("TEST")
                status, _ = await self.request("/api/v2/workspaces", method="POST",
                                              body={"name": "Other", "root": "C:/different"})
            self.assertEqual(status, 503)
            self.assertEqual(self.rows(), before)

    async def test_health_change_after_observation_rejects_commit(self):
        def observed(root):
            self.health.hold("shutdown")
            return WorkspaceRoot(root, FileIdentity(1, 2))
        self.observer = observed
        status, error = await self.request("/api/v2/workspaces", method="POST",
                                          body={"name": "Project", "root": "C:/project"})
        self.assertEqual((status, error["error"]["code"]), (503, "ADMISSION_CLOSED"))
        self.assertEqual(self.rows(), ((), (), ()))

    async def test_commit_failure_rolls_back_and_closes_health_without_path_leak(self):
        workspace = await self.create_workspace()
        before = self.rows()
        with patch.object(SqliteUnitOfWork, "commit", side_effect=sqlite3.OperationalError("private-path-and-token")):
            status, error = await self.request("/api/v2/sessions", method="POST",
                body={"workspace_id": workspace["id"], "title": "Repair"})
        self.assertEqual(status, 503)
        self.assertNotIn("private-path", json.dumps(error))
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertEqual(self.rows(), before)

    async def test_original_worker_blocks_capture_and_server_close_until_retired(self):
        entered, finish = threading.Event(), threading.Event()
        def observe(root):
            entered.set()
            if not finish.wait(5):
                raise RuntimeError("Test observer timed out")
            return WorkspaceRoot(root, FileIdentity(1, 2))
        self.observer = observe
        request = asyncio.create_task(self.create_workspace())
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                with self.health.lifecycle.hold_ingress():
                    self.fail("Capture entered while the original writer was active")
            closing = asyncio.create_task(self.server.close())
            await asyncio.sleep(0.02)
            self.assertFalse(closing.done())
        finally:
            finish.set()
        await closing
        # Closing the socket may lose the receipt; the original mutation still retires.
        await asyncio.gather(request, return_exceptions=True)
        self.assertEqual(len(self.rows()[0]), 1)
        with self.health.lifecycle.hold_ingress() as proof:
            proof.require_held()


if __name__ == "__main__":
    unittest.main()
