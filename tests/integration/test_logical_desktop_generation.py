"""Actual logical desktop composition, authenticated controls and retained exit."""

import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts import desktop_generation_v2, desktop_profiles_v2, desktop_profiles_v3, desktop_profiles_v4, logical_observation_v1
from contracts.api import validate_http_response
from contracts.desktop_v1 import desktop_to_json
from devflow.bootstrap import run_desktop
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease, InstanceAlreadyRunning
from devflow.runtime.ports.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.runtime.ports.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.runtime.queries import RunQueries
from tests.api.test_desktop import HEADER, startup
from tests.integration import test_dynamic_desktop_generation as support


@unittest.skipUnless(os.name == "nt", "Actual Windows desktop ownership and authenticated loopback")
class LogicalDesktopGenerationTests(unittest.IsolatedAsyncioTestCase):
    logical_tools_agent = False
    compaction_agent = False
    async def test_current_profile_send_observation_controls_and_retained_shutdown(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        marker = workspace / "note.txt"
        marker.write_bytes(b"Original workspace")
        db = SqliteDatabase(data / "business.sqlite3")
        ready, binding, transport = asyncio.Event(), {}, support._Transport()
        secret = "logical-desktop-private-marker"
        combined = self.logical_tools_agent or self.compaction_agent
        profiles_codec = (desktop_profiles_v4 if self.compaction_agent else
                          desktop_profiles_v3 if combined else desktop_profiles_v2)
        profiles_route = f"/desktop-profiles/v{4 if self.compaction_agent else 3 if combined else 2}/"

        def listening(stream, value, *, protocol_version):
            binding.update(value)
            ready.set()

        with patch("devflow.bootstrap.write_listening_pipe", listening):
            boot = asyncio.create_task(run_desktop(data, desktop_to_json("StartupRequest", startup(
                required_capabilities=[profiles_codec.CONTRACT_VERSION, "desktop-generation.v2", "logical-observation.v1", "run.control"])),
                logical_agent=not combined, logical_tools_agent=self.logical_tools_agent,
                compaction_agent=self.compaction_agent,
                http_transport_factory=lambda spec: transport))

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
            self.assertTrue({"desktop-generation.v1", "desktop-profiles.v1", "run.recover"}.isdisjoint(binding["capabilities"]))

            async def open_socket(method, route, body=None, *, key=None):
                payload = b"" if body is None else json.dumps(body).encode()
                reader, writer = await asyncio.open_connection(binding["host"], binding["port"])
                headers = "" if key is None else f"Idempotency-Key: {key}\r\nX-DevFlow-HITL-Version: 1\r\n"
                writer.write((f"{method} {route} HTTP/1.1\r\nHost: {binding['host']}:{binding['port']}\r\n"
                    f"Authorization: {HEADER}\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(payload)}\r\n{headers}\r\n").encode() + payload)
                await writer.drain()
                return reader, writer

            async def exchange(method, route, body=None, expected=200, *, key=None, operation=None):
                reader, writer = await open_socket(method, route, body, key=key)
                try:
                    response = await asyncio.wait_for(reader.read(), 30)
                finally:
                    writer.close()
                    await writer.wait_closed()
                head, document = response.split(b"\r\n\r\n", 1)
                self.assertEqual(int(head.split()[1]), expected, document)
                self.assertIn(b"Cache-Control: no-store", head)
                self.assertNotIn(secret.encode(), response)
                value = json.loads(document)
                if operation:
                    validate_http_response(operation, expected, value, version=2)
                return value

            instance = {"instance_id": binding["instance_id"]}
            proposal = {"config_id": "logical_choice", "expected_version": None, "provider_id": "openai",
                "endpoint": "https://example.invalid/v1", "credential_ref": "opaque", "model_id": "offline",
                "thinking": False, "streaming": False}
            registered = await exchange("POST", profiles_route + "register", instance | {
                "idempotency_key": "register", "proposal": proposal})
            profiles_codec.validate_profiles("MutationResult", registered)
            self.assertEqual(registered["record"]["policy"]["policy_id"],
                "desktop-agent-compaction-v1" if self.compaction_agent else
                "desktop-agent-logical-v1" if combined else "desktop-readonly-logical-v1")
            self.assertEqual(set(registered["record"]["capabilities"]),
                {"workspace_read", "workspace_write", "process_execute"} if combined else {"workspace_read"})
            place = await exchange("POST", "/api/v2/workspaces", {"name": "Workspace", "root": str(workspace)}, 201)
            session = await exchange("POST", "/api/v2/sessions", {"workspace_id": place["id"], "title": "Send"}, 201)
            request = {"contract_version": "logical-run.v1", "text": "Inspect the workspace", "execution_mode": "controlled_local",
                "model": {"provider_id": "openai", "api_profile": "openai.responses.v1", "model_id": "offline",
                          "configuration_ref": "logical_choice"},
                "execution_limits": {"mode": "loop_only.v1", "max_loops": 2}}
            prepared = await exchange("POST", "/desktop-generation/v2/prepare", instance | {
                "contract_version": "desktop-generation.v2", "session_id": session["id"], "idempotency_key": "create",
                "confirmation_scope": "original_main_send", "request": request})
            desktop_generation_v2.validate_generation("PreparedGeneration", prepared)
            self.assertEqual(prepared["profile_sha256"], registered["record"]["profile_sha256"])
            try:
                started = await exchange("POST", "/desktop-generation/v2/confirm", instance | {
                    "intent": prepared["intent"], "confirmation_id": "original_send", "secret": secret})
            except TimeoutError:
                if not self.compaction_agent:
                    raise
                # Unknown delivery permits only a secretless original-intent read.
                started = await exchange("POST", "/desktop-generation/v2/resolve", instance | {
                    "intent": prepared["intent"]})
            desktop_generation_v2.validate_generation("GenerationStatus", started)
            self.assertEqual(started["confirmation_id"], "original_send")
            run_id = started["run"]["id"]
            self.assertEqual(started["execution"], "started")
            await asyncio.wait_for(transport.sent.wait(), 90)
            route = "/logical-observation/v1/runs/" + run_id
            snapshot = await exchange("GET", route)
            logical_observation_v1.encode_snapshot(snapshot)
            self.assertNotIn("budget", snapshot)
            self.assertEqual(snapshot["accounting"]["limits"], request["execution_limits"])
            self.assertEqual(snapshot["accounting"]["consumed"]["logical_steps"], 1)
            self.assertGreater(snapshot["accounting"]["reserved"]["tokens"], 0)
            mismatch = await exchange("GET", "/api/v2/runs/" + run_id, expected=409)
            self.assertEqual(mismatch["error"]["code"], "RUN_OBSERVATION_PROTOCOL_MISMATCH")
            stream, writer = await open_socket("GET", route + "/events")
            try:
                head = await asyncio.wait_for(stream.readuntil(b"\r\n\r\n"), 10)
                self.assertTrue(head.startswith(b"HTTP/1.1 200"))
                versions = set()
                async with asyncio.timeout(15):
                    while versions != {2, 3}:
                        frame = await stream.readuntil(b"\n\n")
                        if frame.startswith(b":"):
                            continue
                        fields = dict(line.split(": ", 1) for line in frame.decode().strip().split("\n"))
                        event = json.loads(fields["data"])
                        logical_observation_v1.validate_sse_event(fields["id"], fields["event"], event)
                        versions.add(event["schema_version"])
            finally:
                writer.close()
                await writer.wait_closed()
            paused = await exchange("POST", "/api/v2/runs/" + run_id + "/pause", {
                "expected_pause_generation": snapshot["run"]["pause_generation"]}, 202, key="pause", operation="pauseRun")
            self.assertEqual(paused["run"]["pause_status"], "requested")
            continued = await exchange("POST", "/api/v2/runs/" + run_id + "/continue", {
                "expected_pause_generation": paused["run"]["pause_generation"]}, key="continue", operation="continueRun")
            self.assertEqual(continued["run"]["pause_status"], "active")
            guidance = await exchange("POST", "/api/v2/runs/" + run_id + "/inputs", {
                "kind": "guidance", "text": "Keep the original workspace"}, 201, key="guidance", operation="submitGuidance")
            self.assertEqual(guidance["input"]["status"], "received")
            for operation, body in (("register", {"idempotency_key": "change", "proposal": proposal | {
                    "expected_version": 1, "model_id": "other"}}), ("revoke", {
                    "idempotency_key": "revoke", "config_id": "logical_choice", "expected_version": 1})):
                rejected = await exchange("POST", profiles_route + operation, instance | body, 409)
                self.assertEqual(rejected["error_code"], "DESKTOP_PROFILE_IN_USE")
            current = await exchange("GET", route)
            cancel_body = {"expected_run_version": current["run"]["version"]}
            cancelled = await exchange("POST", "/api/v2/runs/" + run_id + "/cancel", cancel_body,
                202, key="cancel", operation="cancelRun")
            self.assertEqual(cancelled["status"], "cancelling")
            await asyncio.wait_for(transport.closing.wait(), 20)
            resolved = await exchange("POST", "/desktop-generation/v2/resolve", instance | {"intent": prepared["intent"]})
            self.assertEqual(resolved["run"], started["run"])
            self.assertEqual(transport.requests, 1)
            boot.cancel()
            boot.cancel()
            await asyncio.sleep(0)
            self.assertFalse(boot.done())
            with self.assertRaises(InstanceAlreadyRunning):
                with DataDirectoryLease(data):
                    pass
            with db.snapshot() as reader:
                self.assertEqual(tuple(reader.execute("SELECT graph_version,state_schema_version,budget_limits,deadline_at "
                    "FROM run_configurations WHERE run_id=?", (run_id,)).fetchone()),
                    ((FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION, None, None) if self.compaction_agent else
                     (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION, None, None)))
                self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (run_id,)).fetchone()[0], 1)
                self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
            transport.release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(boot), 60)
        with DataDirectoryLease(data), db.snapshot() as reader:
            final = RunQueries(db).logical_snapshot(run_id)
            logical_observation_v1.encode_snapshot(final)
            self.assertEqual((final["run"]["status"], final["run"]["validation_status"]), ("cancelled", "not_run"))
            self.assertEqual(final["accounting"]["consumed"]["logical_steps"], 1)
            self.assertEqual(final["accounting"]["reserved"], {"tokens": 0, "active_seconds": 0.0})
            self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
            self.assertEqual(reader.execute("SELECT count(*) FROM messages WHERE usage_class='run_result'").fetchone()[0], 1)
            for value in (secret, sha256(secret.encode()).hexdigest()):
                self.assertNotIn(value, str(tuple(reader.iterdump())))
                for path in (data / "artifacts").rglob("*"):
                    if path.is_file():
                        self.assertNotIn(value.encode(), path.read_bytes())
        self.assertEqual((transport.requests, transport.closes), (1, 1))
        self.assertEqual(marker.read_bytes(), b"Original workspace")

    async def test_conflicting_or_untyped_composition_selection_is_rejected_before_io(self):
        with tempfile.TemporaryDirectory() as directory:
            for flags in ({"logical_agent": True, "readonly_agent": True}, {"logical_agent": 1},
                    {"logical_tools_agent": 1}, {"logical_tools_agent": True, "logical_agent": True},
                    {"logical_tools_agent": True, "readonly_agent": True}, {"compaction_agent": 1},
                    {"compaction_agent": True, "logical_tools_agent": True},
                    {"compaction_agent": True, "logical_agent": True},
                    {"compaction_agent": True, "readonly_agent": True}):
                with self.subTest(flags=flags), self.assertRaises(ValueError):
                    await run_desktop(Path(directory), b"", **flags)
            self.assertEqual(list(Path(directory).iterdir()), [])


class CombinedDesktopGenerationTests(LogicalDesktopGenerationTests):
    logical_tools_agent = True


class CompactionDesktopGenerationTests(LogicalDesktopGenerationTests):
    compaction_agent = True


if __name__ == "__main__":
    unittest.main()
