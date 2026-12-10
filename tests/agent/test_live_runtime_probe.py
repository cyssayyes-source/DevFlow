"""Offline preflight of the same isolated task entry used for live DeepSeek."""

import asyncio
from argparse import Namespace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.agent.role_instructions import role_instruction
from devflow.runtime.agent_sources import _PREFIX
from tests.agent.live_runtime_probe import run_probe
from tests.models.generic_fixtures import tool_response


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace required")
class RuntimeProbeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_actual_services_read_replay_and_finalize_with_offline_sdk(self):
        calls, transports, closed, callback_errors = [], [], [], []
        marker = None
        reread = None

        def transport(spec):
            async def respond(request):
                nonlocal marker, reread
                role = spec.document()["role"]
                body = loads(request.content)
                calls.append((role, body))
                self.assertEqual(body["messages"][0]["content"], role_instruction(role).content.decode())
                self.assertEqual(body["thinking"], {"type": "disabled"})
                self.assertEqual(request.headers["authorization"], "Bearer offline-probe-secret")
                states = []
                for message in body["messages"]:
                    try:
                        content = message.get("content") or ""
                        value = json.loads(content.removeprefix(_PREFIX))
                    except (ValueError, TypeError):
                        continue
                    if isinstance(value, dict) and value.get("format") == "devflow.agent-state.v2":
                        states.append(value)
                    if message["role"] == "tool":
                        self.assertEqual(value["outcome"], "succeeded")
                        history = loads(value["content"])
                        self.assertEqual(history["format"], "devflow.tool-history.v1")
                        facts = history["facts"]
                        if message["tool_call_id"] == "probe_native_read":
                            self.assertEqual(facts["coverage"], "result_data_excerpt")
                            self.assertTrue(facts["truncated"])
                            self.assertGreater(facts["result"]["data_ref"]["size_bytes"], 65536)
                            self.assertLess(len(message["content"].encode()), 16384)
                            data = facts["data"]
                            reread = {**data["reread"], "max_lines": 1,
                                      "start_line": data["data"]["start_line"] + data["result_line_count"] - 1}
                        else:
                            self.assertEqual(message["tool_call_id"], "probe_bounded_reread")
                            self.assertEqual(facts["coverage"], "complete_result_data")
                            marker = facts["data"]["data"]["lines"][0]
                self.assertEqual(len(states), 1)
                state = states[0]
                if role == "planner":
                    path = Path(directory) / "workspace" / "marker.txt"
                    path.write_bytes((b"line " + b"x" * 795 + b"\n") * 99 + path.read_bytes())
                    criteria = state["requirements"]["value"]["acceptance"]
                    payload = {"kind": "plan_proposal", "steps": [{"step_id": "inspect", "ordinal": 1,
                        "objective": "Read and report the marker", "goal_ids": ["read_marker"], "depends_on": [],
                        "required": True, "acceptance": criteria, "constraints": [], "capabilities": ["workspace_read"]}]}
                elif role == "actor" and marker is None:
                    arguments = reread or {"path": "marker.txt", "start_line": 1, "max_lines": 100}
                    return httpx.Response(200, json=tool_response("deepseek", name="read_marker_file",
                        arguments=arguments, call_id="probe_native_read" if reread is None else "probe_bounded_reread"))
                elif role == "actor":
                    payload = {"kind": "step_candidate", "rationale": "Observed " + marker, "evidence_ids": []}
                else:
                    evidence = [item["evidence_id"] for item in state["evidence"]]
                    self.assertTrue(evidence)
                    self.assertEqual(state["plan"]["value"]["steps"][0]["acceptance_status"],
                                     "accepted" if role == "reporter" else "pending")
                    payload = ({"kind": "accept_step", "rationale": "Marker observed",
                        "criterion_ids": ["marker_observed"], "evidence_ids": evidence} if role == "evaluator" else
                        {"kind": "final_report", "report": marker, "evidence_ids": evidence})
                return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
                    "role": "assistant", "content": json.dumps(payload)}}],
                    "usage": {"prompt_tokens": 40, "completion_tokens": 20}})

            class TrackedTransport(httpx.MockTransport):
                async def aclose(self):
                    closed.append(self)
                    await super().aclose()

            async def checked_respond(request):
                try:
                    return await respond(request)
                except Exception as error:
                    callback_errors.append(error)
                    raise

            current = TrackedTransport(checked_respond)
            transports.append(current)
            return current

        with tempfile.TemporaryDirectory() as directory:
            with patch("tests.agent.live_runtime_probe.read_probe_secret", return_value="offline-probe-secret"), \
                    patch("tests.agent.live_runtime_probe.tempfile.mkdtemp", return_value=directory):
                report = await run_probe(Namespace(model="offline", credential_file=Path("unused")),
                                         http_transport_factory=transport)
            if callback_errors:
                raise callback_errors[0]
            self.assertEqual(report["status"], "passed", report)
            self.assertEqual(report["run_status"], "succeeded")
            self.assertFalse(report["claim_retained"])
            self.assertTrue(report["marker_observed"] and report["marker_in_result"])
            self.assertTrue(report["graph_drained"] and report["models_drained"])
            self.assertTrue(report["tools_drained"])
            self.assertEqual(len(report["attempts"]), 6)
            self.assertEqual(len(report["physical_requests"]), 6)
            self.assertEqual([row["status"] for row in report["tool_calls"]], ["succeeded", "succeeded"])
            self.assertTrue(all(row["status"] == "completed" and row["local_retirement_ref"] for row in report["attempts"]))
            self.assertEqual(report["final_result"], marker)
            persisted = (Path(directory) / "report.json").read_bytes()
            self.assertNotIn(b"offline-probe-secret", persisted)
            self.assertEqual(loads(persisted), report)
        self.assertEqual([role for role, _ in calls], ["planner", "actor", "actor", "actor", "evaluator", "reporter"])
        self.assertEqual(len(transports), 6)
        self.assertEqual(closed, transports)

    async def test_connection_failure_retains_actual_attempt_and_claim_without_secret(self):
        closed = []

        def transport(spec):
            async def respond(request):
                raise httpx.ConnectError("offline-probe-secret", request=request)

            class TrackedTransport(httpx.MockTransport):
                async def aclose(self):
                    closed.append(self)
                    await super().aclose()

            return TrackedTransport(respond)

        with tempfile.TemporaryDirectory() as directory:
            with patch("tests.agent.live_runtime_probe.read_probe_secret", return_value="offline-probe-secret"), \
                    patch("tests.agent.live_runtime_probe.tempfile.mkdtemp", return_value=directory):
                report = await run_probe(Namespace(model="offline", credential_file=Path("unused")),
                                         http_transport_factory=transport)
            self.assertEqual(report["status"], "failed")
            self.assertTrue(report["claim_retained"])
            self.assertNotEqual(report["run_status"], "succeeded")
            self.assertEqual(len(report["attempts"]), 1)
            self.assertEqual(len(report["physical_requests"]), 1)
            self.assertEqual(report["attempts"][0]["error_code"], "MODEL_CONNECTION_ERROR")
            self.assertTrue(report["attempts"][0]["local_retirement_ref"])
            self.assertEqual(report["tool_calls"], [])
            self.assertTrue(report["graph_drained"] and report["models_drained"] and report["tools_drained"])
            persisted = (Path(directory) / "report.json").read_bytes()
            self.assertNotIn(b"offline-probe-secret", persisted)
            self.assertEqual(loads(persisted), report)
        self.assertEqual(len(closed), 1)


if __name__ == "__main__":
    unittest.main()
