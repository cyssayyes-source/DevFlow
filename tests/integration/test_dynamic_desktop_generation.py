"""An initially empty production desktop selects its registered profile for a Run."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from contracts.desktop_v1 import desktop_to_json
from devflow.bootstrap import run_desktop
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease, InstanceAlreadyRunning
from tests.support.run_queries import run_queries
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from tests.api.test_desktop import HEADER, startup


class _Transport(httpx.AsyncBaseTransport):
    def __init__(self):
        self.sent = asyncio.Event()
        self.closing = asyncio.Event()
        self.release = asyncio.Event()
        self.requests = 0
        self.closes = 0

    async def handle_async_request(self, request):
        self.requests += 1
        self.sent.set()
        await asyncio.Future()

    async def aclose(self):
        self.closes += 1
        self.closing.set()
        await self.release.wait()


@unittest.skipUnless(os.name == "nt", "Actual Windows desktop ownership")
class DynamicDesktopGenerationTests(unittest.IsolatedAsyncioTestCase):
    async def test_registered_profile_drives_original_sdk_and_retained_shutdown(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (workspace / "note.txt").write_bytes(b"Original workspace")
        db = SqliteDatabase(data / "business.sqlite3")
        ready = asyncio.Event()
        binding = {}
        transport = _Transport()

        def listening(stream, value, *, protocol_version):
            binding.update(value)
            ready.set()

        with patch("devflow.bootstrap.write_listening_pipe", listening):
            boot = asyncio.create_task(run_desktop(data, desktop_to_json("StartupRequest", startup(
                required_capabilities=["desktop-profiles.v1", "desktop-generation.v1"])),
                readonly_agent=True, http_transport_factory=lambda spec: transport))
            async def finish():
                transport.release.set()
                if not boot.done():
                    boot.cancel()
                try:
                    await asyncio.wait_for(asyncio.shield(boot), 60)
                except asyncio.CancelledError:
                    pass
            self.addAsyncCleanup(finish)
            await asyncio.wait_for(ready.wait(), 30)

            async def exchange(route, body, expected=200):
                payload = json.dumps(body).encode()
                reader, writer = await asyncio.open_connection(binding["host"], binding["port"])
                try:
                    writer.write((f"POST {route} HTTP/1.1\r\nHost: {binding['host']}:{binding['port']}\r\n"
                        f"Authorization: {HEADER}\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(payload)}\r\n\r\n").encode() + payload)
                    await writer.drain()
                    response = await asyncio.wait_for(reader.read(), 30)
                finally:
                    writer.close()
                    await writer.wait_closed()
                head, document = response.split(b"\r\n\r\n", 1)
                self.assertEqual(int(head.split()[1]), expected, document)
                return json.loads(document)

            instance = {"instance_id": binding["instance_id"]}
            proposal = {"config_id": "choice", "expected_version": None, "provider_id": "openai",
                "endpoint": "https://example.invalid/v1", "credential_ref": "opaque", "model_id": "offline",
                "thinking": False, "streaming": False}
            registered = await exchange("/desktop-profiles/v1/register", instance | {
                "idempotency_key": "register", "proposal": proposal})
            self.assertEqual(registered["selection_mode"], "current_on_prepare")
            self.assertEqual(registered["record"]["policy"]["policy_id"], "desktop-readonly-v2")
            place = await exchange("/api/v2/workspaces", {"name": "Workspace", "root": str(workspace)}, 201)
            session = await exchange("/api/v2/sessions", {"workspace_id": place["id"], "title": "Original"}, 201)
            request = {"text": "Inspect the workspace", "execution_mode": "controlled_local",
                "model": {"provider_id": "openai", "api_profile": "openai.responses.v1",
                    "model_id": "offline", "configuration_ref": "choice"},
                "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 50000,
                    "max_output_tokens_per_attempt": 4096, "max_active_seconds": 600,
                    "deadline_seconds": 1200, "max_graph_steps": 100}}
            prepared = await exchange("/desktop-generation/v1/prepare", instance | {
                "session_id": session["id"], "idempotency_key": "create", "confirmation_scope": "native",
                "request": request})
            self.assertEqual(prepared["profile_sha256"], registered["record"]["profile_sha256"])
            started = await exchange("/desktop-generation/v1/confirm", instance | {
                "intent": prepared["intent"], "confirmation_id": "confirmation", "secret": "fake-dynamic-marker"})
            run_id = started["run"]["id"]
            self.assertEqual(started["execution"], "started")
            await asyncio.wait_for(transport.sent.wait(), 90)
            with db.snapshot() as reader:
                self.assertEqual(tuple(reader.execute(
                    "SELECT graph_version,state_schema_version FROM run_configurations WHERE run_id=?",
                    (run_id,)).fetchone()), (CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION))
                self.assertTrue(reader.execute("SELECT 1 FROM graph_segments WHERE run_id=?", (run_id,)).fetchone())
            for route, body in (("register", {"idempotency_key": "change", "proposal": proposal | {
                    "expected_version": 1, "model_id": "other"}}), ("revoke", {
                    "idempotency_key": "revoke", "config_id": "choice", "expected_version": 1})):
                rejected = await exchange("/desktop-profiles/v1/" + route, instance | body, 409)
                self.assertEqual(rejected["error_code"], "DESKTOP_PROFILE_IN_USE")
            boot.cancel()
            await asyncio.wait_for(transport.closing.wait(), 20)
            boot.cancel()
            self.assertFalse(boot.done())
            with self.assertRaises(InstanceAlreadyRunning):
                with DataDirectoryLease(data):
                    pass
            with db.snapshot() as reader:
                self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0], 1)
                self.assertEqual(reader.execute("SELECT config_version FROM provider_configuration_heads WHERE config_id='choice'").fetchone()[0], 1)
            transport.release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(boot), 60)
        with DataDirectoryLease(data), db.snapshot() as reader:
            run = run_queries(db).snapshot(run_id)["run"]
            self.assertEqual((run["status"], run["validation_status"]), ("cancelled", "not_run"))
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE run_id=? AND type='run.finished'", (run_id,)).fetchone()[0], 1)
            self.assertNotIn("fake-dynamic-marker", str(tuple(reader.iterdump())))
        self.assertEqual((transport.requests, transport.closes), (1, 1))


if __name__ == "__main__":
    unittest.main()
