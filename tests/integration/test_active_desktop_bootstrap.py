"""The actual optional desktop composition retains original generation and exit."""

import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from contracts.desktop_v1 import desktop_to_json
from devflow.bootstrap import run_desktop
from devflow.infrastructure.sqlite.instance import DataDirectoryLease, InstanceAlreadyRunning
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.desktop_execution import DesktopExecutionOptions
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.application.runs.profiles import TrustedRunProfiles
from tests.api.test_desktop import HEADER, startup
from tests.integration import test_execution_owner as owner_fixture


@unittest.skipUnless(os.name == "nt", "Uses actual Windows owner, stores and desktop HTTP server")
class ActiveDesktopBootstrapTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = owner_fixture.ExecutionOwnerTests()
        self.f.addCleanup = self.addCleanup
        self.f.addAsyncCleanup = self.addAsyncCleanup
        self.f.enterAsyncContext = self.enterAsyncContext
        await self.f.asyncSetUp()
        self.configuration = self.f.runs.configuration(self.f.run["id"])
        self.options = DesktopExecutionOptions(TrustedRunProfiles((self.f.profiled,)), self.f.bindings,
            ApprovalRedactionPolicy("desktop_bootstrap_test", 1))
        await self.f.saver.close()
        self.f.probe.close()
        self.f.lease.close()
        self.workspace = tempfile.TemporaryDirectory(prefix="devflow-bootstrap-workspace-")
        self.addCleanup(self.workspace.cleanup)
        Path(self.workspace.name, "note.txt").write_bytes(b"Original workspace bytes")
        self.ready, self.entered = asyncio.Event(), asyncio.Event()
        self.release_request = asyncio.Event()
        self.transports, self.sent = [], []
        self.boot = None
        self.addAsyncCleanup(self.close_boot)

    def transport(self, spec):
        async def handle(request):
            self.sent.append(request)
            self.entered.set()
            await self.release_request.wait()
            return self.f.response(spec, request)
        transport = owner_fixture.RetainedTransport(handle)
        self.transports.append(transport)
        return transport

    def listening(self, stream, response, *, protocol_version):
        self.binding = response
        self.ready.set()

    async def launch(self, options=None):
        self.capture = patch("devflow.bootstrap.write_listening_pipe", self.listening)
        self.capture.start()
        self.addCleanup(self.capture.stop)
        request = startup(required_capabilities=["desktop.lifecycle", "run.observe", "desktop-generation.v1"])
        self.boot = asyncio.create_task(run_desktop(self.f.root, desktop_to_json("StartupRequest", request),
            execution_options=options or self.options, http_transport_factory=self.transport))
        await asyncio.wait_for(self.ready.wait(), 30)
        self.assertIn("desktop-generation.v1", self.binding["capabilities"])
        self.assertIn("run.control", self.binding["capabilities"])
        self.assertNotIn("run.recover", self.binding["capabilities"])
        ready = await self.exchange("GET", "/desktop/v1/readiness")
        self.assertEqual(ready["phase"], "ready")

    async def socket(self, method, route, body=None, *, command_key=None):
        payload = b"" if body is None else json.dumps(body).encode()
        reader, writer = await asyncio.open_connection(self.binding["host"], self.binding["port"])
        command_headers = "" if command_key is None else f"Idempotency-Key: {command_key}\r\nX-DevFlow-HITL-Version: 1\r\n"
        headers = (f"{method} {route} HTTP/1.1\r\nHost: {self.binding['host']}:{self.binding['port']}\r\n"
            f"Authorization: {HEADER}\r\nContent-Type: application/json\r\nContent-Length: {len(payload)}\r\n{command_headers}\r\n")
        writer.write(headers.encode() + payload)
        await writer.drain()
        return reader, writer

    async def exchange(self, method, route, body=None, status=200, *, command_key=None):
        reader, writer = await self.socket(method, route, body, command_key=command_key)
        try:
            response = await asyncio.wait_for(reader.read(), 30)
        finally:
            writer.close()
            await writer.wait_closed()
        head, data = response.split(b"\r\n\r\n", 1)
        self.assertTrue(head.startswith(f"HTTP/1.1 {status} ".encode()), response)
        return json.loads(data)

    async def prepare(self):
        workspace = await self.exchange("POST", "/api/v2/workspaces",
            {"name": "Actual external workspace", "root": self.workspace.name}, status=201)
        session = await self.exchange("POST", "/api/v2/sessions",
            {"workspace_id": workspace["id"], "title": "Native generation"}, status=201)
        body = {"instance_id": self.binding["instance_id"], "session_id": session["id"],
            "idempotency_key": "bootstrap_create", "confirmation_scope": "original_native_document",
            "request": {"text": "Explain this workspace", "execution_mode": "controlled_local",
                "model": self.configuration["model"], "budget": self.configuration["budget"]}}
        prepared = await self.exchange("POST", "/desktop-generation/v1/prepare", body)
        self.assertTrue(prepared["status"]["confirmable"])
        return prepared["intent"]

    def assert_lease_held(self):
        with self.assertRaises(InstanceAlreadyRunning):
            with DataDirectoryLease(self.f.root):
                self.fail("The original desktop must still own this data directory")

    async def close_boot(self):
        self.release_request.set()
        for transport in self.transports:
            transport.release_close.set()
        if self.boot is not None:
            if not self.boot.done():
                self.boot.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(self.boot), 60)
            except asyncio.CancelledError:
                pass

    async def test_original_sdk_close_keeps_bootstrap_stores_during_repeated_cancellation(self):
        await self.launch()
        reference = await self.prepare()
        result = await self.exchange("POST", "/desktop-generation/v1/confirm", {
            "instance_id": self.binding["instance_id"], "intent": reference,
            "confirmation_id": "native_confirmation", "secret": "bootstrap-private-marker"})
        run_id = result["run"]["id"]
        self.assertEqual(result["execution"], "started")
        await asyncio.wait_for(self.entered.wait(), 90)
        self.boot.cancel()
        await asyncio.wait_for(self.transports[0].closing.wait(), 15)
        self.boot.cancel()
        await asyncio.sleep(0)
        self.assertFalse(self.boot.done())
        self.assert_lease_held()
        with self.f.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()[0], "cancelling")
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0], 1)
        self.transports[0].release_close.set()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(self.boot), 60)
        self.assertEqual((len(self.sent), self.transports[0].close_count), (1, 1))
        with DataDirectoryLease(self.f.root), self.f.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()[0], "cancelled")
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0], 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE run_id=? AND type='run.finished'", (run_id,)).fetchone()[0], 1)
            self.assertNotIn("bootstrap-private-marker", str(tuple(reader.iterdump())))

    async def test_same_run_http_controls_keep_original_pause_receipts_through_cancel(self):
        await self.launch()
        reference = await self.prepare()
        result = await self.exchange("POST", "/desktop-generation/v1/confirm", {
            "instance_id": self.binding["instance_id"], "intent": reference,
            "confirmation_id": "native_controls", "secret": "bootstrap-control-marker"})
        run_id = result["run"]["id"]
        await asyncio.wait_for(self.entered.wait(), 90)
        pause = await self.exchange("POST", f"/api/v2/runs/{run_id}/pause", {"expected_pause_generation": 0},
            status=202, command_key="pause-original")
        self.assertEqual(pause["run"]["pause_status"], "requested")
        continued = await self.exchange("POST", f"/api/v2/runs/{run_id}/continue", {"expected_pause_generation": 1},
            command_key="continue-original")
        self.assertEqual(continued["run"]["pause_status"], "active")
        current = (await self.exchange("GET", f"/api/v2/runs/{run_id}"))["run"]
        cancel = await self.exchange("POST", f"/api/v2/runs/{run_id}/cancel", {"expected_run_version": current["version"]},
            status=202, command_key="cancel-original")
        self.assertEqual(cancel["status"], "cancelling")
        await asyncio.wait_for(self.transports[0].closing.wait(), 10)
        self.assert_lease_held()
        with self.f.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0], 1)
        self.transports[0].release_close.set()
        async with asyncio.timeout(30):
            while (await self.exchange("GET", f"/api/v2/runs/{run_id}"))["run"]["status"] != "cancelled":
                await asyncio.sleep(0.02)
        self.assertEqual(await self.exchange("POST", f"/api/v2/runs/{run_id}/pause", {"expected_pause_generation": 0},
            status=202, command_key="pause-original"), pause)
        self.assertEqual(await self.exchange("POST", f"/api/v2/runs/{run_id}/continue", {"expected_pause_generation": 1},
            command_key="continue-original"), continued)
        self.assertEqual(await self.exchange("POST", f"/api/v2/runs/{run_id}/cancel", {"expected_run_version": current["version"]},
            status=202, command_key="cancel-original"), cancel)
        self.assertEqual((len(self.sent), self.transports[0].close_count), (1, 1))

    async def test_confirm_thread_commits_during_bootstrap_exit_without_install_or_send(self):
        await self.launch()
        reference = await self.prepare()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        original = RunCreationIntentService.confirm
        def confirm(service, *args, **kwargs):
            result = original(service, *args, **kwargs)
            entered.set()
            release.wait(30)
            return result
        with patch.object(RunCreationIntentService, "confirm", confirm):
            reader, writer = await self.socket("POST", "/desktop-generation/v1/confirm", {
                "instance_id": self.binding["instance_id"], "intent": reference,
                "confirmation_id": "commit_before_exit", "secret": "bootstrap-private-marker"})
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 20))
                writer.close()
                await writer.wait_closed()
                self.boot.cancel()
                await asyncio.sleep(0.05)
                self.boot.cancel()
                self.assertFalse(self.boot.done())
                self.assert_lease_held()
            finally:
                release.set()
                writer.close()
                await writer.wait_closed()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(self.boot), 30)
        with DataDirectoryLease(self.f.root), self.f.db.snapshot() as connection:
            run_id = connection.execute("SELECT run_id FROM run_creation_intents WHERE id=?", (reference["intent_id"],)).fetchone()[0]
            self.assertEqual(connection.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()[0], "cancelled")
            self.assertEqual(connection.execute("SELECT count(*) FROM command_receipts WHERE scope=?", ("run_credential:" + run_id,)).fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0], 0)
        self.assertEqual(self.sent, [])

    async def test_invalid_trusted_profile_never_listens_and_releases_original_startup_resources(self):
        invalid = replace(self.options, bindings=())
        with patch("devflow.bootstrap.write_listening_pipe", side_effect=AssertionError("No invalid listener")):
            with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_TOOL_BINDING_UNAVAILABLE"):
                await run_desktop(self.f.root, desktop_to_json("StartupRequest", startup()), execution_options=invalid)
        with DataDirectoryLease(self.f.root):
            pass
        self.assertEqual(self.sent, [])
