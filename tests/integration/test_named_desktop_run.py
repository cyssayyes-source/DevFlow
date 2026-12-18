"""Normal desktop HTTP generation executes exact named tools and drains owners."""

import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from contracts import desktop_generation_v2, logical_observation_v2
from contracts.desktop_v1 import desktop_to_json
from devflow.bootstrap import compose_desktop_execution, run_desktop
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from tests.api.test_desktop import HEADER, startup
from tests.models.generic_fixtures import tool_response


@unittest.skipUnless(os.name == "nt", "Actual original Windows workspace and desktop owners")
class NamedDesktopRunTests(unittest.IsolatedAsyncioTestCase):
    async def test_directory_and_named_write_use_original_approval_and_complete(self):
        asyncio.get_running_loop().set_debug(False)
        data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (workspace / "original.txt").write_bytes(b"original\n")
        database = SqliteDatabase(data / "business.sqlite3")
        ready, listening, requests, closed, owners = asyncio.Event(), {}, [], [], []

        write_version = None

        def compose(options, **kwargs):
            nonlocal write_version
            value = compose_desktop_execution(options, **kwargs)
            write_version = options.agent_catalog.tools["write_file"]["version"]
            owners.append(value.owner)
            return value

        def transport(spec):
            role = spec.document()["role"]

            def response(request):
                requests.append(role)
                if role == "actor" and requests.count("actor") == 1:
                    result = tool_response("openai", name="list_directory", arguments={
                        "path": ".", "max_depth": 1, "max_entries": 20}, call_id="directory_original")
                    result["output"].extend(tool_response("openai", name="write_file", arguments={
                        "path": "created.txt", "mode": "create", "content": "approved content\n",
                        "before": {"exists": False, "sha256": None}, "encoding": "utf-8", "newline": "lf"},
                        call_id="write_original")["output"])
                    return httpx.Response(200, json=result)
                if role == "planner":
                    payload = {"kind": "plan_proposal", "steps": [{"step_id": "inspect", "ordinal": 1,
                        "objective": "Inspect directory and create the requested file", "goal_ids": ["original_request"],
                        "depends_on": [], "required": True, "acceptance": [{"criterion_id": "request_addressed",
                            "kind": "semantic", "requirement_ref": "original_request"}],
                        "constraints": [], "capabilities": ["workspace_read", "workspace_write"]}]}
                elif role == "actor":
                    payload = {"kind": "step_candidate", "rationale": "Original tool results recorded", "evidence_ids": []}
                else:
                    with database.snapshot() as reader:
                        candidate = reader.execute("SELECT candidate_ref FROM role_candidates "
                            "WHERE kind='step_candidate' ORDER BY rowid DESC LIMIT 1").fetchone()[0]
                    payload = ({"kind": "accept_step", "rationale": "Requested result inspected",
                        "criterion_ids": ["request_addressed"], "evidence_ids": [candidate]} if role == "evaluator" else
                        {"kind": "final_report", "report": "Created the approved file.", "evidence_ids": [candidate]})
                return httpx.Response(200, json={"status": "completed", "output": [{"type": "message",
                    "role": "assistant", "status": "completed", "content": [{"type": "output_text",
                        "text": json.dumps(payload)}]}], "usage": {"input_tokens": 13, "output_tokens": 7}})

            class Transport(httpx.MockTransport):
                async def aclose(self):
                    closed.append(role)
                    await super().aclose()

            return Transport(response)

        def announce(stream, value, *, protocol_version):
            listening.update(value)
            ready.set()

        with patch("devflow.bootstrap.write_listening_pipe", announce), patch(
                "devflow.bootstrap.compose_desktop_execution", compose):
            boot = asyncio.create_task(run_desktop(data, desktop_to_json("StartupRequest", startup(
                required_capabilities=["desktop-profiles.v3", "desktop-generation.v2", "logical-observation.v2", "run.control"])),
                logical_tools_agent=True, http_transport_factory=transport))

            async def cleanup():
                if not boot.done():
                    boot.cancel()
                try:
                    await asyncio.wait_for(asyncio.shield(boot), 60)
                except asyncio.CancelledError:
                    pass
            self.addAsyncCleanup(cleanup)
            await asyncio.wait_for(ready.wait(), 30)

            async def exchange(method, path, body=None, expected=200, *, key=None):
                encoded = b"" if body is None else json.dumps(body).encode()
                reader, writer = await asyncio.open_connection(listening["host"], listening["port"])
                headers = "" if key is None else f"Idempotency-Key: {key}\r\nX-DevFlow-HITL-Version: 1\r\n"
                try:
                    writer.write((f"{method} {path} HTTP/1.1\r\nHost: {listening['host']}:{listening['port']}\r\n"
                        f"Authorization: {HEADER}\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(encoded)}\r\n{headers}\r\n").encode() + encoded)
                    await writer.drain()
                    raw = await asyncio.wait_for(reader.read(), 30)
                finally:
                    writer.close()
                    await writer.wait_closed()
                head, result = raw.split(b"\r\n\r\n", 1)
                self.assertEqual(int(head.split()[1]), expected, result)
                return json.loads(result)

            instance = {"instance_id": listening["instance_id"]}
            await exchange("POST", "/desktop-profiles/v3/register", instance | {"idempotency_key": "configure",
                "proposal": {"config_id": "named", "expected_version": None, "provider_id": "openai",
                    "endpoint": "https://example.invalid/v1", "credential_ref": "opaque", "model_id": "offline",
                    "thinking": False, "streaming": False}})
            place = await exchange("POST", "/api/v2/workspaces", {"name": "Workspace", "root": str(workspace)}, 201)
            session = await exchange("POST", "/api/v2/sessions", {"workspace_id": place["id"], "title": "Named run"}, 201)
            prepared = await exchange("POST", "/desktop-generation/v2/prepare", instance | {
                "contract_version": "desktop-generation.v2", "session_id": session["id"], "idempotency_key": "create",
                "confirmation_scope": "original_main_send", "request": {"contract_version": "logical-run.v1",
                    "text": "List files and create created.txt", "execution_mode": "controlled_local",
                    "model": {"provider_id": "openai", "api_profile": "openai.responses.v1", "model_id": "offline",
                        "configuration_ref": "named"}, "execution_limits": {"mode": "loop_only.v1", "max_loops": 5}}})
            started = await exchange("POST", "/desktop-generation/v2/confirm", instance | {
                "intent": prepared["intent"], "confirmation_id": "original_send", "secret": "offline-run-secret"})
            desktop_generation_v2.validate_generation("GenerationStatus", started)
            run_id, snapshot = started["run"]["id"], None
            route = "/logical-observation/v2/runs/" + run_id
            try:
                async with asyncio.timeout(100):
                    while True:
                        snapshot = await exchange("GET", route)
                        driver = owners[0]._handles[run_id].driver
                        self.assertIsNone(driver._outcome, driver._outcome)
                        logical_observation_v2.encode_snapshot(snapshot)
                        self.assertNotIn(snapshot["run"]["status"], ("failed", "cancelled", "recovering"), snapshot)
                        approval = snapshot["approval"]
                        if (approval is not None and approval["status"] == "pending"
                                and snapshot["run"]["status"] == "waiting_approval"):
                            break
                        await asyncio.sleep(0.25)
            except TimeoutError:
                with database.snapshot() as reader:
                    calls = [dict(row) for row in reader.execute("SELECT id,operation,status,result FROM tool_calls")]
                    events = [dict(row) for row in reader.execute("SELECT type,payload FROM run_events ORDER BY seq DESC LIMIT 8")]
                self.fail(str({"requests": requests, "snapshot": snapshot, "calls": calls, "events": events}))
            self.assertFalse((workspace / "created.txt").exists())
            self.assertEqual((approval["review"]["tool_name"], approval["review"]["tool_version"]), ("write_file", write_version))
            decision = await exchange("POST", "/api/v2/approvals/" + approval["id"] + "/decision", {
                "decision": "approve", "approval_revision": approval["approval_revision"],
                "expected_approval_version": approval["version"], "expected_run_version": snapshot["run"]["version"]},
                202, key="approve_original")
            logical_observation_v2.validate_control_response("decideApproval", 202, decision)
            driver = owners[0]._handles[run_id].driver
            try:
                outcome = await asyncio.wait_for(driver.wait(), 600)
                self.assertEqual(outcome.status, "succeeded", outcome)
            except TimeoutError:
                with database.snapshot() as reader:
                    calls = [dict(row) for row in reader.execute("SELECT id,operation,status,result FROM tool_calls")]
                    events = [dict(row) for row in reader.execute("SELECT type,payload FROM run_events "
                        "WHERE type NOT LIKE 'accounting.%' ORDER BY seq DESC LIMIT 12")]
                self.fail(str({"requests": requests, "phase": driver.phase, "position": driver.position,
                    "turn": str(driver._turn_task), "calls": calls, "events": events}))
            snapshot = await exchange("GET", route)
            logical_observation_v2.encode_snapshot(snapshot)
            self.assertEqual(snapshot["run"]["status"], "succeeded", snapshot)
            self.assertEqual((workspace / "created.txt").read_bytes(), b"approved content\n")
            self.assertEqual(requests, ["planner", "actor", "actor", "evaluator", "reporter"])
            with database.snapshot() as reader:
                self.assertEqual(reader.execute("SELECT count(*) FROM tool_calls WHERE status='succeeded' AND adopted=1").fetchone()[0], 2)
                self.assertEqual(reader.execute("SELECT count(*) FROM patch_authorizations").fetchone()[0], 1)
                self.assertEqual(reader.execute("SELECT count(*) FROM tool_group_results").fetchone()[0], 1)
                self.assertEqual(reader.execute("SELECT count(*) FROM agent_loop_events").fetchone()[0], 0)
                self.assertEqual(reader.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
                self.assertEqual(reader.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
            await cleanup()
        with DataDirectoryLease(data):
            pass
        self.assertEqual(len(closed), len(requests))


if __name__ == "__main__":
    unittest.main()
