"""Interrupted actor calls never execute; consumes A retry-code fix cb09f60."""

import asyncio
import os
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.artifacts import ArtifactRef
from devflow.tools.readonly import ReadOnlyTools
from tests.models.streaming_fixtures import WireStream, event
from tests.models.test_owned_graph_stop import CountedTransport
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class PartialToolContract(AgentRuntimeFixture):
    native_read = True
    streaming = True

    def setUp(self):
        self.setup_agent()
        self.length_limited = True
        self.actor_wire = None

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def http_transport(self, spec):
        transport = CountedTransport(lambda request: self.response(spec, request))
        self.transports.append(transport)
        return transport

    def response(self, spec, request):
        if spec.document()["role"] != "actor":
            return super().response(spec, request)
        self.requests.append(("actor", request))
        self.assertTrue(loads(request.content)["tools"])
        arguments = '{"path":"hello.txt"' if self.length_limited else '{"path":"hello.txt","start_line":1,"max_lines":20}'
        identity = {"id": "actor_partial", "model": self.profile["model_id"]}
        if self.provider_id == "openai":
            call = {"id": "item_partial", "type": "function_call", "call_id": "call_partial",
                "name": "read_note", "arguments": arguments, "status": "in_progress"}
            frames = [event({"type": "response.created", "sequence_number": 0,
                "response": {**identity, "status": "in_progress", "output": []}}, "response.created"),
                event({"type": "response.output_item.added", "sequence_number": 1,
                    "output_index": 0, "item": {**call, "arguments": ""}}, "response.output_item.added"),
                event({"type": "response.function_call_arguments.delta", "sequence_number": 2,
                    "item_id": call["id"], "output_index": 0, "delta": arguments},
                    "response.function_call_arguments.delta")]
            if self.length_limited:
                frames.append(event({"type": "response.incomplete", "sequence_number": 3,
                    "response": {**identity, "status": "incomplete", "output": [call],
                        "incomplete_details": {"reason": "max_output_tokens"},
                        "usage": {"input_tokens": 13, "output_tokens": 7}}}, "response.incomplete"))
        else:
            base = {**identity, "object": "chat.completion.chunk"}
            frames = [event({**base, "choices": [{"index": 0, "delta": {
                "role": "assistant", "reasoning_content": "fixture private reasoning",
                "tool_calls": [{"index": 0, "id": "call_partial", "type": "function",
                    "function": {"name": "read_note", "arguments": arguments[:8]}}]}, "finish_reason": None}]}),
                event({**base, "choices": [{"index": 0, "delta": {"tool_calls": [
                    {"index": 0, "function": {"arguments": arguments[8:]}}]}, "finish_reason": None}]})]
            if self.length_limited:
                frames.extend([event({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "length"}]}),
                    event({**base, "choices": [], "usage": {"prompt_tokens": 13, "completion_tokens": 7}}),
                    event("[DONE]")])
        self.actor_wire = WireStream(frames)
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=self.actor_wire)

    def records(self):
        with self.db.snapshot() as connection:
            return {table: [dict(row) for row in connection.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                for table in ("model_steps", "model_attempts", "model_usage_evidence", "model_retirements",
                    "budget_accounts", "role_candidates", "role_tool_groups", "role_tool_mappings", "tool_calls",
                    "tool_observations", "tool_group_results", "workspace_claims", "run_events")}

    async def actor_boundary(self):
        await self.prepare_first_request()
        for _ in range(24):
            actors = [row for row in self.records()["model_steps"] if row["role"] == "actor"]
            if actors and any(task.node == "request_once" for task in self.position.tasks):
                self.assertEqual(len(actors), 1)
                self.assertEqual([role for role, _ in self.requests], ["planner"])
                return actors[0]
            await self.next_segment()
        self.fail("Actual RunGraph did not prepare the actor request")

    async def assert_partial_call_rejected(self):
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("Partial tool output cannot execute")):
            step = await self.actor_boundary()
            origin = self.position
            segment = self.segment()
            self.position = await self.coordinator.advance(origin, segment)
            saved = self.records()
            attempt = next(row for row in saved["model_attempts"] if row["model_step_id"] == step["id"])
            current = next(row for row in saved["model_steps"] if row["id"] == step["id"])
            result = loads(attempt["result"])
            self.assertEqual(attempt["status"], "failed")
            self.assertIsNone(current["accepted_attempt_id"])
            self.assertFalse(result["response_complete"])
            self.assertIsNone(result["continuation_ref"])
            self.assertEqual(result["error_code"],
                "MODEL_RESPONSE_INCOMPLETE" if self.length_limited else "MODEL_STREAM_INCOMPLETE")
            self.assertIsNotNone(attempt["local_retirement_ref"])
            self.assertEqual(current["status"], "retry_wait")
            self.assertIsNotNone(attempt["retry_at"])
            self.assertIsNotNone(attempt["retry_ref"])
            self.assertTrue(self.actor_wire.closed)
            self.assertTrue(any(task.node == "retry_gate" for task in self.position.tasks))
            evidence = loads(self.store.read_internal(ArtifactRef(**result["response_ref"]), run_id=self.run["id"]))
            self.assertNotIn("message", evidence)
            self.assertEqual(evidence["transport"]["terminal_seen"], self.length_limited)
            self.assertEqual(self.store.read_internal(ArtifactRef(**evidence["transport"]["raw_ref"]),
                run_id=self.run["id"]), b"".join(self.actor_wire.frames))
            self.assertEqual(result["usage"]["measurement_quality"], "measured" if self.length_limited else "unknown")
            charged = 20 if self.length_limited else attempt["reserved_tokens"]
            self.assertEqual(attempt["charged_tokens"], charged)
            account = saved["budget_accounts"][0]
            self.assertEqual((account["consumed_tokens"], account["reserved_tokens"]), (20 + charged, 0))
            for table in ("role_tool_groups", "role_tool_mappings", "tool_calls", "tool_observations", "tool_group_results"):
                self.assertEqual(saved[table], [], table)
            self.assertEqual([row["kind"] for row in saved["role_candidates"]], ["plan_proposal"])
            self.assertEqual((len(saved["model_attempts"]), len(saved["model_usage_evidence"]),
                len(saved["model_retirements"]), len(saved["workspace_claims"])), (2, 2, 2, 1))
            self.assertFalse(any(row["type"] == "run.finished" for row in saved["run_events"]))
            self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
            self.assertEqual([transport.close_count for transport in self.transports], [1, 1])
            self.assertTrue(await self.coordinator.drain_cleanup())
            self.assertTrue((await self.driver.stop_and_drain(timeout=5)).writers_stopped)
            with patch.object(self, "http_transport", side_effect=AssertionError("Settled segment cannot redispatch")):
                self.rebuild_runtime()
                recovered = GraphCoordinator(self.scheduler, self.driver_factory,
                    human=self.human, inputs=self.runtime.inputs)
                self.assertEqual(await recovered.advance(origin, segment), self.position)
            self.assertEqual(self.records(), saved)
            self.assertEqual((len(self.requests), len(self.credential_reads), len(self.transports)), (2, 2, 2))

    async def test_truncated_tool_arguments_with_usage_never_form_executable_mapping(self):
        await self.assert_partial_call_rejected()

    async def test_complete_argument_bytes_without_terminal_never_form_executable_mapping(self):
        self.length_limited = False
        await self.assert_partial_call_rejected()


@unittest.skipUnless(os.name == "nt", "Actual Windows read catalog required")
class OpenAIPartialToolTests(PartialToolContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


@unittest.skipUnless(os.name == "nt", "Actual Windows read catalog required")
class DeepSeekPartialToolTests(PartialToolContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    thinking = True


if __name__ == "__main__":
    unittest.main()
