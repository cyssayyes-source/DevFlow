"""Original logical HTTP controls while the context producer is still running."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from contracts.desktop_v1 import desktop_to_json
from devflow.bootstrap import run_desktop
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.application.common.errors import AdmissionDenied
from tests.support.run_queries import run_queries
from tests.api.test_desktop import HEADER, startup
from tests.integration.test_execution_owner import RetainedTransport


@unittest.skipUnless(os.name == "nt", "Original registered Windows desktop owner")
class PreparationControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_cancel_returns_before_original_preparation_worker_retires(self):
        await self.exercise_control(pause_first=False)

    async def test_pause_during_preparation_reaches_a_resumable_boundary(self):
        await self.exercise_control(pause_first=True)

    async def exercise_control(self, *, pause_first):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        db = SqliteDatabase(data / "business.sqlite3")
        ready, entered, requested = asyncio.Event(), asyncio.Event(), asyncio.Event()
        release = threading.Event()
        binding, original, runtime, transports = {}, AgentRuntimeService._build, [], []
        loop, loop_thread = asyncio.get_running_loop(), threading.get_ident()

        def listening(stream, value, *, protocol_version):
            binding.update(value)
            ready.set()

        def build(service, *args, **kwargs):
            self.assertNotEqual(threading.get_ident(), loop_thread)
            if not pause_first:
                original(service, *args, **kwargs)
            runtime.append((service, args[0]))
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(30):
                raise AssertionError("Original preparation worker was not released")
            if pause_first:
                original(service, *args, **kwargs)

        def no_transport(spec):
            if not pause_first:
                raise AssertionError("Cancelled preparation must not open a model transport")

            async def handle(request):
                requested.set()
                await asyncio.Future()

            transport = RetainedTransport(handle)
            transport.release_close.set()
            transports.append(transport)
            return transport

        with patch("devflow.bootstrap.write_listening_pipe", listening), patch.object(AgentRuntimeService, "_build", build):
            boot = asyncio.create_task(run_desktop(data, desktop_to_json("StartupRequest", startup(
                required_capabilities=["desktop-profiles.v2", "desktop-generation.v2", "run.control"])),
                logical_agent=True, http_transport_factory=no_transport))
            try:
                await asyncio.wait_for(ready.wait(), 30)

                async def exchange(route, body, *, key=None, timeout=30):
                    payload = json.dumps(body).encode()
                    reader, writer = await asyncio.open_connection(binding["host"], binding["port"])
                    headers = "" if key is None else f"Idempotency-Key: {key}\r\nX-DevFlow-HITL-Version: 1\r\n"
                    writer.write((f"POST {route} HTTP/1.1\r\nHost: {binding['host']}:{binding['port']}\r\n"
                        f"Authorization: {HEADER}\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(payload)}\r\n{headers}\r\n").encode() + payload)
                    try:
                        await writer.drain()
                        wire = await asyncio.wait_for(reader.read(), timeout)
                    finally:
                        writer.close()
                        await writer.wait_closed()
                    head, document = wire.split(b"\r\n\r\n", 1)
                    status, response = int(head.split()[1]), json.loads(document)
                    self.assertIn(status, {200, 201, 202}, response)
                    return status, response

                instance = {"instance_id": binding["instance_id"]}
                await exchange("/desktop-profiles/v2/register", instance | {"idempotency_key": "profile",
                    "proposal": {"config_id": "preparation_control", "expected_version": None,
                        "provider_id": "openai", "endpoint": "https://example.invalid/v1", "credential_ref": "opaque",
                        "model_id": "offline", "thinking": False, "streaming": False}})
                _, place = await exchange("/api/v2/workspaces", {"name": "Preparation", "root": str(workspace)})
                _, session = await exchange("/api/v2/sessions", {"workspace_id": place["id"], "title": "Control"})
                _, prepared = await exchange("/desktop-generation/v2/prepare", instance | {
                    "contract_version": "desktop-generation.v2", "session_id": session["id"],
                    "idempotency_key": "create", "confirmation_scope": "original_main_send",
                    "request": {"contract_version": "logical-run.v1", "text": "Explain the workspace",
                        "execution_mode": "controlled_local", "model": {"provider_id": "openai", "model_id": "offline",
                            "api_profile": "openai.responses.v1", "configuration_ref": "preparation_control"},
                        "execution_limits": {"mode": "loop_only.v1", "max_loops": 2}}})
                _, started = await exchange("/desktop-generation/v2/confirm", instance | {
                    "intent": prepared["intent"], "confirmation_id": "original_send", "secret": "offline-test-placeholder"})
                run_id = started["run"]["id"]
                await asyncio.wait_for(entered.wait(), 90)
                (service, identity), = runtime
                with db.snapshot() as reader:
                    version = reader.execute("SELECT version FROM runs WHERE id=?", (run_id,)).fetchone()[0]
                    self.assertEqual(reader.execute("SELECT count(*) FROM model_steps WHERE run_id=?", (run_id,)).fetchone()[0], 0)
                request = {"expected_run_version": version}
                if pause_first:
                    with db.snapshot() as reader:
                        generation = reader.execute("SELECT pause_generation FROM runs WHERE id=?", (run_id,)).fetchone()[0]
                    await exchange(f"/api/v2/runs/{run_id}/pause", {
                        "expected_pause_generation": generation}, key="pause-preparing", timeout=5)
                    release.set()
                    async with asyncio.timeout(30):
                        while True:
                            with db.snapshot() as reader:
                                row = reader.execute("SELECT status,pause_status,version FROM runs WHERE id=?", (run_id,)).fetchone()
                            self.assertNotIn(row[0], {"recovering", "recovery_required"})
                            if row[1] == "paused":
                                break
                            await asyncio.sleep(0.02)
                    self.assertFalse(requested.is_set())
                    service.gateway.capture_idle()
                    with db.snapshot() as reader:
                        self.assertEqual(reader.execute("SELECT count(*) FROM model_steps WHERE run_id=?", (run_id,)).fetchone()[0], 1)
                        self.assertEqual(reader.execute("SELECT count(*) FROM model_attempts WHERE run_id=?", (run_id,)).fetchone()[0], 0)
                        self.assertEqual(reader.execute("SELECT count(*) FROM graph_segments WHERE run_id=? AND status='unknown'", (run_id,)).fetchone()[0], 0)
                        generation = reader.execute("SELECT pause_generation FROM runs WHERE id=?", (run_id,)).fetchone()[0]
                    await exchange(f"/api/v2/runs/{run_id}/continue", {
                        "expected_pause_generation": generation}, key="continue-prepared", timeout=5)
                    await asyncio.wait_for(requested.wait(), 30)
                    with db.snapshot() as reader:
                        request = {"expected_run_version": reader.execute("SELECT version FROM runs WHERE id=?", (run_id,)).fetchone()[0]}
                before = time.perf_counter()
                status, receipt = await exchange(f"/api/v2/runs/{run_id}/cancel", request, key="cancel-preparing", timeout=5)
                elapsed = time.perf_counter() - before
                self.assertEqual((status, receipt["status"]), (202, "cancelling"))
                self.assertEqual(release.is_set(), pause_first)
                with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_MODEL_BUSY"):
                    service.gateway.capture_idle()
                self.assertFalse(await service.gateway.drain_run(identity, timeout=0))
                with db.snapshot() as reader:
                    self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0], 1)
                    self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE run_id=? AND type='run.finished'", (run_id,)).fetchone()[0], 0)
                release.set()
                async with asyncio.timeout(30):
                    while True:
                        with db.snapshot() as reader:
                            final = reader.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
                        if final[0] == "cancelled":
                            break
                        await asyncio.sleep(0.02)
                final_run = run_queries(db).logical_snapshot(run_id)["run"]
                self.assertEqual((final_run["status"], final_run["validation_status"]), ("cancelled", "not_run"))
                self.assertEqual(await exchange(f"/api/v2/runs/{run_id}/cancel", request, key="cancel-preparing"), (status, receipt))
                with db.snapshot() as reader:
                    self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0], 0)
                    self.assertEqual(reader.execute("SELECT count(*) FROM model_steps WHERE run_id=?", (run_id,)).fetchone()[0], int(pause_first))
                    self.assertEqual(reader.execute("SELECT count(*) FROM model_attempts WHERE run_id=?", (run_id,)).fetchone()[0], int(pause_first))
                    self.assertEqual(reader.execute("SELECT count(*) FROM model_attempts WHERE run_id=? AND local_retirement_ref IS NULL", (run_id,)).fetchone()[0], 0)
                    self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE run_id=? AND type='run.finished'", (run_id,)).fetchone()[0], 1)
                    unknown = reader.execute("SELECT count(*) FROM graph_segments WHERE run_id=? AND status='unknown'", (run_id,)).fetchone()[0]
                    retired = reader.execute("SELECT count(*) FROM graph_terminal_retirements WHERE run_id=?", (run_id,)).fetchone()[0]
                    if not pause_first:
                        self.assertEqual((unknown, retired), (1, 1))
                self.assertEqual(len(transports), int(pause_first))
                for transport in transports:
                    self.assertEqual(transport.close_count, 1)
                    self.assertTrue(transport.closing.is_set())
                print(json.dumps({"cancel_http_seconds": elapsed, "receipt_before_worker_release": not pause_first,
                    "pause_and_continue": pause_first, "logical_steps": int(pause_first), "model_attempts": int(pause_first),
                    "terminal": "cancelled", "terminal_retirements": retired}), flush=True)
            finally:
                release.set()
                if not boot.done():
                    boot.cancel()
                try:
                    await asyncio.wait_for(asyncio.shield(boot), 60)
                except asyncio.CancelledError:
                    pass


if __name__ == "__main__":
    unittest.main()
