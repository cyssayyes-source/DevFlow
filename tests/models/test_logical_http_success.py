"""Authenticated logical generation reaches its formal result via offline HTTP.

The real bootstrap/profile/intent/credential/Owner path uses default desktop
limits. This is in-process socket evidence, not installed Electron or live LLM
quality acceptance. Only the model response and listening-pipe sink are fixtures.
"""

import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import httpx

from contracts import desktop_generation_v2, desktop_profiles_v2, logical_observation_v1
from contracts.api import validate_http_response
from contracts.desktop_v1 import desktop_to_json
from contracts.model_attempt_v1 import validate_attempt_request, validate_attempt_result
from contracts.validation import loads
from devflow.bootstrap import run_desktop
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.ports.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.tools.validation import canonical_bytes
from tests.api.test_desktop import HEADER, startup
from tests.models.streaming_fixtures import WireStream, event
from tests.models.test_owned_graph_stop import CountedTransport
from tests.runtime.test_attempt_dispatch import setUpModule


@unittest.skipUnless(os.name == "nt", "Original Windows desktop bootstrap and authenticated sockets")
class LogicalHttpSuccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.data = Path(tempfile.mkdtemp(prefix="b123-data-"))
        self.workspace = Path(tempfile.mkdtemp(prefix="b123-workspace-"))
        self.db = SqliteDatabase(self.data / "business.sqlite3")
        self.binding, self.requests, self.transports, self.wires = {}, [], [], []
        self.ready = asyncio.Event()
        self.secret = "b123-offline-run-secret"
        self.boot = None
        self.addAsyncCleanup(self.finish)

    async def finish(self):
        try:
            if self.boot is not None:
                if not self.boot.done():
                    self.boot.cancel()
                # Repeated cancellation must not release original writers.
                while not self.boot.done():
                    try:
                        await asyncio.shield(self.boot)
                    except asyncio.CancelledError:
                        continue
                if not self.boot.cancelled():
                    self.boot.result()
            with DataDirectoryLease(self.data):
                pass
        except BaseException as error:
            error.add_note(f"Retained diagnostic directories: {self.data}, {self.workspace}")
            raise
        shutil.rmtree(self.workspace)
        shutil.rmtree(self.data)

    def listening(self, stream, value, *, protocol_version):
        self.binding.update(value)
        self.ready.set()

    def transport(self, spec):
        def response(request):
            role = spec.document()["role"]
            self.requests.append((role, request))
            if role == "planner":
                payload = {"kind": "plan_proposal", "steps": [{"step_id": "answer", "ordinal": 1,
                    "objective": "Answer the original request", "goal_ids": ["original_request"],
                    "depends_on": [], "required": True, "acceptance": [{"criterion_id": "request_addressed",
                        "kind": "semantic", "requirement_ref": "original_request"}],
                    "constraints": [], "capabilities": []}]}
            elif role == "actor":
                payload = {"kind": "step_candidate", "rationale": "Original answer prepared", "evidence_ids": []}
            else:
                with self.db.snapshot() as reader:
                    candidate, = reader.execute("SELECT candidate_ref FROM role_candidates WHERE kind='step_candidate'").fetchone()
                payload = ({"kind": "accept_step", "rationale": "Original request addressed",
                    "criterion_ids": ["request_addressed"], "evidence_ids": [candidate]} if role == "evaluator" else
                    {"kind": "final_report", "report": "The original request was answered.", "evidence_ids": [candidate]})
            self.assertLessEqual(len(self.requests), 4)
            self.assertEqual(request.url.path, "/v1/chat/completions")
            body = loads(request.content)
            self.assertIs(body["stream"], True)
            self.assertEqual(body["model"], "offline")
            self.assertEqual(bool(body.get("tools")), role == "actor")
            base = {"id": "b123_" + str(len(self.requests)), "model": "offline", "object": "chat.completion.chunk"}
            frames = [event({**base, "choices": [{"index": 0, "delta": {"role": "assistant",
                "content": canonical_bytes(payload).decode(), "reasoning_content": "offline reasoning"}, "finish_reason": None}]}),
                event({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}),
                event({**base, "choices": [], "usage": {"prompt_tokens": 13, "completion_tokens": 7}}), event("[DONE]")]
            wire = WireStream(frames)
            self.wires.append(wire)
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=wire)
        transport = CountedTransport(response)
        self.transports.append(transport)
        return transport

    async def socket(self, method, route, body=None, *, last_event_id=None):
        payload = b"" if body is None else canonical_bytes(body)
        reader, writer = await asyncio.open_connection(self.binding["host"], self.binding["port"])
        extra = "" if last_event_id is None else f"Last-Event-ID: {last_event_id}\r\n"
        writer.write((f"{method} {route} HTTP/1.1\r\nHost: {self.binding['host']}:{self.binding['port']}\r\n"
            f"Authorization: {HEADER}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(payload)}\r\n{extra}\r\n").encode() + payload)
        await writer.drain()
        return reader, writer

    async def exchange(self, method, route, body=None, *, expected=200):
        reader, writer = await self.socket(method, route, body)
        try:
            response = await asyncio.wait_for(reader.read(), 120)
        finally:
            writer.close()
            await writer.wait_closed()
        head, raw = response.split(b"\r\n\r\n", 1)
        self.assertNotIn(self.secret.encode(), response)
        self.assertEqual(int(head.split()[1]), expected, raw)
        self.assertIn(b"Cache-Control: no-store", head)
        return json.loads(raw)

    async def finished_event(self, route):
        reader, writer = await self.socket("GET", route + "/events")
        events = []
        try:
            header = await reader.readuntil(b"\r\n\r\n")
            self.assertTrue(header.startswith(b"HTTP/1.1 200"))
            async with asyncio.timeout(900):
                while True:
                    frame = await reader.readuntil(b"\n\n")
                    if frame.startswith(b":"):
                        continue
                    self.assertNotIn(self.secret.encode(), frame)
                    fields = dict(line.split(": ", 1) for line in frame.decode().strip().split("\n"))
                    document = loads(fields["data"])
                    logical_observation_v1.validate_sse_event(fields["id"], fields["event"], document)
                    events.append(document)
                    if fields["event"] == "run.finished":
                        return events
        finally:
            writer.close()
            await writer.wait_closed()

    async def test_default_logical_http_generation_reaches_original_formal_success(self):
        marker = self.workspace / "unchanged.txt"
        marker.write_bytes(b"No tool operation requested")
        with patch("devflow.bootstrap.write_listening_pipe", self.listening):
            self.boot = asyncio.create_task(run_desktop(self.data, desktop_to_json("StartupRequest", startup(
                required_capabilities=["desktop-profiles.v2", "desktop-generation.v2", "logical-observation.v1"])),
                logical_agent=True, http_transport_factory=self.transport))
            await asyncio.wait_for(self.ready.wait(), 30)
            instance = {"instance_id": self.binding["instance_id"]}
            registered = await self.exchange("POST", "/desktop-profiles/v2/register", instance | {
                "idempotency_key": "profile", "proposal": {"config_id": "b123", "expected_version": None,
                    "provider_id": "deepseek", "endpoint": "https://example.invalid/v1", "credential_ref": "opaque",
                    "model_id": "offline", "thinking": True, "streaming": True}})
            desktop_profiles_v2.validate_profiles("MutationResult", registered)
            workspace = await self.exchange("POST", "/api/v2/workspaces",
                {"name": "B123", "root": str(self.workspace)}, expected=201)
            session = await self.exchange("POST", "/api/v2/sessions",
                {"workspace_id": workspace["id"], "title": "Original request"}, expected=201)
            prepared = await self.exchange("POST", "/desktop-generation/v2/prepare", instance | {
                "contract_version": "desktop-generation.v2", "session_id": session["id"],
                "idempotency_key": "original-send", "confirmation_scope": "original_main_send",
                "request": {"contract_version": "logical-run.v1", "text": "Explain the original request.",
                    "execution_mode": "controlled_local", "execution_limits": {"mode": "loop_only.v1", "max_loops": 4},
                    "model": {"provider_id": "deepseek", "api_profile": "deepseek.chat-completions.v1",
                        "model_id": "offline", "configuration_ref": "b123"}}})
            desktop_generation_v2.validate_generation("PreparedGeneration", prepared)
            self.assertEqual(self.requests, [])
            started = await self.exchange("POST", "/desktop-generation/v2/confirm", instance | {
                "intent": prepared["intent"], "confirmation_id": "original-send", "secret": self.secret})
            desktop_generation_v2.validate_generation("GenerationStatus", started)
            run_id = started["run"]["id"]
            route = "/logical-observation/v1/runs/" + run_id
            events = await self.finished_event(route)
            final = await self.exchange("GET", route)
            logical_observation_v1.encode_snapshot(final)
            self.assertEqual((final["run"]["status"], final["run"]["validation_status"]),
                ("succeeded", "not_run"), {"run": final["run"], "roles": [role for role, _ in self.requests]})
            self.assertEqual([role for role, _ in self.requests], ["planner", "actor", "evaluator", "reporter"])
            self.assertEqual(final["accounting"]["consumed"]["logical_steps"], 4)
            self.assertEqual(final["accounting"]["consumed"]["model_attempts"], 4)
            self.assertEqual(final["accounting"]["consumed"]["tokens"], 80)
            self.assertEqual(final["accounting"]["reserved"], {"tokens": 0, "active_seconds": 0.0})
            self.assertNotIn("budget", final)
            messages = await self.exchange("GET", "/api/v2/sessions/" + session["id"] + "/messages?limit=50")
            validate_http_response("listMessages", 200, messages, version=2)
            result, = [item for item in messages["items"] if item["id"] == final["run"]["result_message_id"]]
            projection = await self.exchange("GET", f"/desktop/v1/runs/{run_id}/projections/{result['content_ref']}"
                f"?sha256={result['content_hash']}&offset=0&limit=4096")
            self.assertEqual(projection["text"], "The original request was answered.")
            original_receipt = await self.exchange("POST", "/desktop-generation/v2/resolve",
                instance | {"intent": prepared["intent"]})
            self.assertEqual(original_receipt["run"], started["run"])
            self.assertEqual(len(self.requests), 4)
            replay = await self.finished_event(route)
            self.assertEqual(replay, events)
            with self.db.snapshot() as reader:
                self.assertEqual(reader.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
                self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
                self.assertEqual(reader.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
                self.assertEqual(reader.execute("SELECT count(*) FROM agent_loop_states").fetchone()[0], 0)
                self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
                self.assertEqual(tuple(reader.execute("SELECT graph_version,state_schema_version,budget_limits,deadline_at "
                    "FROM run_configurations WHERE run_id=?", (run_id,)).fetchone()),
                    (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION, None, None))
                attempts = reader.execute("SELECT * FROM model_attempts ORDER BY rowid").fetchall()
                self.assertEqual(len(attempts), 4)
                for attempt in attempts:
                    request, response = loads(attempt["request"]), loads(attempt["result"])
                    validate_attempt_request(request)
                    validate_attempt_result(response, request=request)
                    self.assertEqual((attempt["status"], attempt["attempt_no"]), ("completed", 1))
                    self.assertTrue(attempt["local_retirement_ref"])
                for forbidden in (self.secret, sha256(self.secret.encode()).hexdigest()):
                    self.assertNotIn(forbidden, "\n".join(reader.iterdump()))
            self.assertEqual([transport.close_count for transport in self.transports], [1] * 4)
            self.assertTrue(all(wire.closed for wire in self.wires))
            shutdown = await self.exchange("POST", "/desktop/v1/shutdown",
                {"protocol_version": 1, "request_id": "original-exit", "action": "cancel_and_exit"})
            self.assertEqual(shutdown["request_id"], "original-exit")
            async with asyncio.timeout(120):
                while not shutdown["safe_to_exit"]:
                    await asyncio.sleep(0.05)
                    shutdown = await self.exchange("GET", "/desktop/v1/shutdown")
                    self.assertEqual(shutdown["request_id"], "original-exit")
            self.assertTrue(shutdown["evidence_refs"])
            self.assertIsNone(await asyncio.wait_for(asyncio.shield(self.boot), 120))
        with DataDirectoryLease(self.data):
            self.assertEqual(marker.read_bytes(), b"No tool operation requested")
        for path in (self.data / "artifacts").rglob("*"):
            if path.is_file():
                self.assertNotIn(self.secret.encode(), path.read_bytes())


class LogicalHttpCleanupTests(unittest.IsolatedAsyncioTestCase):
    async def test_close_failure_preserves_diagnostic_stores(self):
        fixture = LogicalHttpSuccessTests()
        with tempfile.TemporaryDirectory() as data, tempfile.TemporaryDirectory() as workspace:
            fixture.data, fixture.workspace = Path(data), Path(workspace)
            marker = fixture.data / "original"
            marker.write_bytes(b"retained")

            async def fail():
                raise RuntimeError("Original close failed")

            fixture.boot = asyncio.create_task(fail())
            await asyncio.wait({fixture.boot})
            with self.assertRaisesRegex(RuntimeError, "Original close failed"):
                await fixture.finish()
            self.assertEqual(marker.read_bytes(), b"retained")
            self.assertTrue(fixture.workspace.is_dir())

    async def test_unreleased_lease_preserves_stores(self):
        from devflow.infrastructure.sqlite.instance import InstanceAlreadyRunning

        fixture = LogicalHttpSuccessTests()
        with tempfile.TemporaryDirectory() as data, tempfile.TemporaryDirectory() as workspace:
            fixture.data, fixture.workspace, fixture.boot = Path(data), Path(workspace), None
            with DataDirectoryLease(fixture.data):
                with self.assertRaises(InstanceAlreadyRunning):
                    await fixture.finish()
                self.assertTrue(fixture.data.is_dir())
                self.assertTrue(fixture.workspace.is_dir())


if __name__ == "__main__":
    unittest.main()
