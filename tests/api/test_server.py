import asyncio
import json
from pathlib import Path
import tempfile
import threading
import unittest

from contracts.desktop_v1 import desktop_from_json, desktop_to_json
from devflow.api.content import ProjectionContentService
from devflow.api.desktop import DesktopSession, DrainFacts
from devflow.api.server import DesktopHttpServer, HttpLimits
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.health import HealthGate
from devflow.application.common.artifacts import ArtifactAccessDenied
from tests.api.test_desktop import HEADER, TOKEN, VERSIONS, Runtime, startup


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.health = HealthGate()
        self.runtime = Runtime(self.health)
        self.session = DesktopSession(self.health, self.runtime, versions=VERSIONS, capabilities=("run.control",))
        self.flushed = asyncio.Event()
        self.server = await DesktopHttpServer(self.session, on_safe_response=self.flushed.set).start()
        self.addAsyncCleanup(self.server.close)
        self.session.accept_startup(desktop_to_json("StartupRequest", startup()), host=self.server.host, port=self.server.port)

    def request_bytes(self, target="/desktop/v1/readiness", *, method="GET", headers=(), body=b"", authenticated=True):
        items = [f"{method} {target} HTTP/1.1", f"Host: {self.server.host}:{self.server.port}"]
        if authenticated:
            items.append("Authorization: " + HEADER)
        items.extend(headers)
        return ("\r\n".join(items) + "\r\n\r\n").encode() + body

    async def raw(self, request):
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port)
        try:
            writer.write(request)
            await writer.drain()
            document = await asyncio.wait_for(reader.read(), 3)
        finally:
            writer.close()
            await writer.wait_closed()
        head, body = document.split(b"\r\n\r\n", 1)
        lines = head.decode().split("\r\n")
        status = int(lines[0].split()[1])
        headers = dict(line.lower().split(": ", 1) for line in lines[1:])
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(headers["connection"], "close")
        self.assertEqual(int(headers["content-length"]), len(body))
        self.assertNotIn(TOKEN.encode(), document)
        return status, body

    async def request(self, **kwargs):
        status, document = await self.raw(self.request_bytes(**kwargs))
        return status, json.loads(document)

    async def test_real_socket_readiness_and_shutdown_response_precedes_exit_signal(self):
        status, result = await self.request()
        self.assertEqual(status, 200)
        self.assertEqual(result["phase"], "reconciling")
        self.runtime.started = True
        self.health.finish_reconcile(self.health.snapshot().revision)
        self.assertEqual((await self.request())[1]["phase"], "ready")
        self.assertEqual((await self.request(target="/desktop/v1/shutdown"))[0], 409)
        command = desktop_to_json("ShutdownRequest", {"protocol_version": 1, "request_id": "stop", "action": "cancel_and_exit"})
        request = dict(target="/desktop/v1/shutdown", method="POST", body=command,
                       headers=("Content-Type: application/json", f"Content-Length: {len(command)}"))
        status, result = await self.request(**request)
        self.assertEqual(status, 200)
        self.assertFalse(result["safe_to_exit"])
        self.assertFalse(self.flushed.is_set())
        self.runtime.active = ()
        self.runtime.drain = DrainFacts(True, True, True, True, True, True, True)
        self.runtime.references = ("evidence",)
        status, document = await self.raw(self.request_bytes(target="/desktop/v1/shutdown"))
        self.assertEqual(status, 200)
        self.assertTrue(desktop_from_json("ShutdownStatus", document)["safe_to_exit"])
        await asyncio.wait_for(self.flushed.wait(), 1)

    async def test_authentication_precedes_route_and_projection_lookup(self):
        for path in ("/desktop/v1/readiness", "/missing", "/desktop/v1/runs/r/projections/p?sha256=" + "a" * 64 + "&offset=0&limit=1"):
            with self.subTest(path=path):
                status, result = await self.request(target=path, authenticated=False)
                self.assertEqual(status, 401)
                self.assertEqual(result["error_code"], "AUTHENTICATION_REQUIRED")
        self.session.revoke()
        self.assertEqual((await self.request())[0], 401)

    async def test_framing_host_origin_and_smuggling_rejections(self):
        for headers, code in (
            (("Host: attacker.invalid",), 400),
            (("Origin: http://127.0.0.1",), 403),
            (("Authorization: " + HEADER,), 400),
            (("Content-Length: 0", "Content-Length: 0"), 400),
            (("Transfer-Encoding: chunked", "Content-Length: 0"), 400),
            (("Content-Length: +1",), 400),
            (("Content-Length: 1",), 400),
            (("Content-Length: 999999",), 413),
            (("Bad : value",), 400),
            (("Header: a\nInjected: value",), 400),
            (("Expect: 100-continue",), 400),
        ):
            with self.subTest(headers=headers):
                self.assertEqual((await self.request(headers=headers))[0], code)
        status, _ = await self.raw(self.request_bytes().replace(f"{self.server.host}:{self.server.port}".encode(), b"localhost"))
        self.assertEqual(status, 400)
        self.assertEqual((await self.request(target="http://127.0.0.1/desktop/v1/readiness"))[0], 400)
        self.assertEqual((await self.request(method="OPTIONS"))[0], 405)
        self.assertEqual((await self.request(target="/missing"))[0], 404)

    async def test_post_type_and_strict_json_and_query(self):
        self.assertEqual((await self.request(target="/desktop/v1/shutdown", method="POST"))[0], 415)
        for body in (b'{"request_id":"a","request_id":"b"}', b'"\xff"', b'{}'):
            with self.subTest(body=body):
                status, _ = await self.request(target="/desktop/v1/shutdown", method="POST", body=body,
                                               headers=("Content-Type: application/json", f"Content-Length: {len(body)}"))
                self.assertEqual(status, 400)
        for query in ("unexpected=1", "sha256=a&offset=0&offset=1", "sha256=a&offset=-1&limit=1",
                      "sha256=a&offset=%30&limit=1", "sha256=a&offset=0&limit=1&path=secret"):
            with self.subTest(query=query):
                self.assertEqual((await self.request(target="/desktop/v1/runs/r/projections/p?" + query))[0], 400)
        self.assertEqual((await self.request(target="/desktop/v1/readiness?x=1"))[0], 400)

    async def test_internal_errors_never_echo_exception_messages(self):
        def failed():
            raise RuntimeError("private database path " + TOKEN)
        self.runtime.startup_evidence = failed
        status, result = await self.request()
        self.assertEqual(status, 500)
        self.assertEqual(result, {"protocol_version": 1, "error_code": "INTERNAL_ERROR"})

    async def test_single_connection_cannot_pipeline_second_mutation(self):
        command = desktop_to_json("ShutdownRequest", {"protocol_version": 1, "request_id": "stop", "action": "cancel_and_exit"})
        second = self.request_bytes(target="/desktop/v1/shutdown", method="POST", body=command,
                                    headers=("Content-Type: application/json", f"Content-Length: {len(command)}"))
        status, _ = await self.raw(self.request_bytes() + second)
        self.assertEqual(status, 200)
        self.assertEqual(self.runtime.requests, [])

    async def test_close_waits_for_dispatched_worker_before_revoking_credentials(self):
        entered, finish = threading.Event(), threading.Event()
        original = self.runtime.startup_evidence
        def blocked():
            entered.set()
            if not finish.wait(3):
                raise RuntimeError("Test worker timed out")
            return original()
        self.runtime.startup_evidence = blocked
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port)
        writer.write(self.request_bytes())
        await writer.drain()
        await asyncio.wait_for(asyncio.to_thread(entered.wait, 2), 3)
        closing = asyncio.create_task(self.server.close())
        await asyncio.sleep(0.02)
        self.assertFalse(closing.done())
        finish.set()
        await asyncio.wait_for(closing, 3)
        # Either the queued response or EOF is allowed once shutdown starts;
        # the invariant is that closing did not abandon the active worker.
        await reader.read()
        writer.close()
        await writer.wait_closed()

    async def test_real_registered_projection_and_raw_access_denial(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        database = SqliteDatabase(root / "business.sqlite3")
        database.initialize()
        with database.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES ('w', 'one', 'C:/one', 'volume:one', '2026-12-06T00:00:00Z')")
            tx.execute("INSERT INTO sessions VALUES ('s', 'w', 'one', NULL, '2026-12-06T00:00:00Z')")
            tx.execute("INSERT INTO runs (id,session_id,workspace_id,status,graph_thread_id,created_at) VALUES ('r','s','w','queued','devflow:run:r','2026-12-06T00:00:00Z')")
            tx.commit()
        registry = SqliteArtifactRegistry(database)
        blobs = root / "blobs"
        blobs.mkdir()
        store = LocalArtifactStore(blobs, registry)
        raw = store.publish_raw("r", b"secret")
        with database.transaction() as tx:
            registry.register(tx, raw, kind="raw", created_at="2026-12-06T00:00:00Z")
            tx.commit()
        projection = store.publish_projection("r", "a\U0001f600b".encode(), source_artifact_id=raw.reference.artifact_id, projection_rule_version=1)
        with database.transaction() as tx:
            registry.register(tx, projection, kind="display", created_at="2026-12-06T00:00:00Z")
            tx.commit()
        session = self.session
        class Authorization:
            def authenticate(self, value):
                session.authenticate(value)
            def require_run_access(self, run_id):
                if run_id != "r":
                    raise ArtifactAccessDenied("Denied")
        self.server._content = ProjectionContentService(Authorization(), registry, store)
        def target(record):
            return f"/desktop/v1/runs/r/projections/{record.reference.artifact_id}?sha256={record.reference.sha256}&offset=1&limit=1"
        status, result = await self.request(target=target(projection))
        self.assertEqual(status, 200)
        self.assertEqual(result["text"], "\U0001f600")
        self.assertEqual(result["next_offset"], 2)
        self.assertEqual((await self.request(target=target(raw)))[0], 404)


class ServerLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_body_is_bounded_without_running_shutdown(self):
        health = HealthGate()
        runtime = Runtime(health)
        session = DesktopSession(health, runtime, versions=VERSIONS, capabilities=())
        server = await DesktopHttpServer(session, limits=HttpLimits(read_timeout=0.1)).start()
        self.addAsyncCleanup(server.close)
        session.accept_startup(desktop_to_json("StartupRequest", startup()), host=server.host, port=server.port)
        reader, writer = await asyncio.open_connection(server.host, server.port)
        writer.write((f"POST /desktop/v1/shutdown HTTP/1.1\r\nHost: {server.host}:{server.port}\r\n"
                      f"Authorization: {HEADER}\r\nContent-Type: application/json\r\nContent-Length: 3\r\n\r\n{{").encode())
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 1)
        self.assertIn(b"408 Request Timeout", response)
        self.assertEqual(runtime.requests, [])
        writer.close()
        await writer.wait_closed()

    async def test_slow_header_and_connection_capacity_are_bounded(self):
        health = HealthGate()
        session = DesktopSession(health, Runtime(health), versions=VERSIONS, capabilities=())
        server = await DesktopHttpServer(session, limits=HttpLimits(connections=1, read_timeout=0.1)).start()
        self.addAsyncCleanup(server.close)
        first_reader, first_writer = await asyncio.open_connection(server.host, server.port)
        second_reader, second_writer = await asyncio.open_connection(server.host, server.port)
        try:
            try:
                self.assertEqual(await asyncio.wait_for(second_reader.read(), 1), b"")
            except ConnectionResetError:
                pass
            first_writer.write(b"GET /")
            await first_writer.drain()
            response = await asyncio.wait_for(first_reader.read(), 1)
            self.assertIn(b"408 Request Timeout", response)
            self.assertIn(b"REQUEST_TIMEOUT", response)
        finally:
            for writer in (first_writer, second_writer):
                writer.close()
                try:
                    await writer.wait_closed()
                except ConnectionResetError:
                    pass

    async def test_oversized_header_rejects_before_body_or_business_lookup(self):
        health = HealthGate()
        session = DesktopSession(health, Runtime(health), versions=VERSIONS, capabilities=())
        server = await DesktopHttpServer(session, limits=HttpLimits(header_bytes=1024)).start()
        self.addAsyncCleanup(server.close)
        reader, writer = await asyncio.open_connection(server.host, server.port)
        writer.write(b"GET / HTTP/1.1\r\nPadding: " + b"x" * 2048 + b"\r\n\r\n")
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 1)
        self.assertIn(b"431 Request Header Fields Too Large", response)
        writer.close()
        await writer.wait_closed()


if __name__ == "__main__":
    unittest.main()
