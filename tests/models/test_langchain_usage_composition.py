"""Complete ChatModel responses without usage retain adoption and billing facts.

The source/dispatch/Gateway and persistent ModelCall are actual components;
HTTP and the later trusted billing observation are deterministic fixtures.
No tool execution or full Agent/public-generation acceptance is claimed.
"""

from dataclasses import asdict
import unittest

import httpx

from contracts.validation import loads
from devflow.agent.graph_adapter import GraphConflict
from devflow.agent.role_output_v2 import decode_tool_candidate, prepare_generic_role_output
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION, LangChainTransport
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.errors import IdempotencyConflict
from devflow.runtime.sources_v2 import GenericContextSourceService
from tests.integration.test_langchain_dispatch import _LangChainFixture
from tests.models.generic_fixtures import tool_response
from tests.models.streaming_fixtures import WireStream, event
from tests.models.test_owned_graph_stop import CountedTransport


class _UsageFixture(_LangChainFixture):
    async def checkpoint_check(self, identity, prepared):
        await self.driver.verify_prepared_step(identity, prepared)
        self.checkpoints.append(prepared)

    def http_transport_factory(self, spec):
        self.assertEqual(spec, self.spec)
        transport = CountedTransport(self.http_handler)
        self.http_transports.append(transport)
        return transport

    async def http_handler(self, request):
        provider, measurement = self.measurements[-1]
        transport = provider._transport
        self.assertIs(type(transport), LangChainTransport)
        self.assertIs(transport.supplied_http_transport.inner, self.http_transports[-1])
        self.assertEqual(measurement, self.prepared_context.measurement)
        self.assertEqual(measurement.request_bytes, len(request.content))
        expected_path = "/v1/responses" if self.provider_id == "openai" else "/v1/chat/completions"
        self.assertEqual((request.method, request.url.host, request.url.path), ("POST", "provider.test", expected_path))
        self.http_calls.append(request)
        response = tool_response(self.provider_id, name=self.provider_name,
            arguments=self.arguments, call_id=self.provider_call_id)
        response.pop("usage")
        if not self.streaming:
            reply = httpx.Response(200, json=response)
            self.response_bytes = reply.content
            return reply
        identity = {"id": "usage_missing_response", "model": self.profile["model_id"]}
        if self.provider_id == "openai":
            frames = [event({"type": "response.created", "sequence_number": 0,
                "response": {**identity, "status": "in_progress", "output": []}}, "response.created"),
                event({"type": "response.completed", "sequence_number": 1,
                    "response": {**identity, **response}}, "response.completed")]
        else:
            message = response["choices"][0]["message"]
            message["tool_calls"][0]["index"] = 0
            base = {**identity, "object": "chat.completion.chunk"}
            frames = [event({**base, "choices": [{"index": 0, "delta": message, "finish_reason": None}]}),
                event({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}),
                event("[DONE]")]
        self.wire = WireStream(frames)
        self.response_bytes = b"".join(frames)
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=self.wire)

    async def ready_request(self):
        self.checkpoints, self.wire = [], None
        await self.prepare_request()
        self.prepared_step = self.register_step()
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "checkpoints.sqlite3"))
        self.driver = self.make_driver()
        position = await self.driver.start({"identity": asdict(self.identity),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            "model_request": asdict(ModelRoleRequest(self.prepared_step.request_id, "actor", "usage-missing"))})
        position = await self.driver.advance(position)
        self.assertEqual(position.tasks[-1].node, "request_once")
        with self.assertRaises(GraphConflict):
            await self.gateway.request_once(self.identity, self.prepared_step)
        self.assert_unsent(steps=1)
        return position

    def records(self):
        with self.db.snapshot() as connection:
            return {table: [dict(row) for row in connection.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                for table in ("model_steps", "model_attempts", "model_usage_evidence", "model_retirements",
                    "budget_accounts", "role_candidates", "role_tool_groups", "role_tool_mappings",
                    "tool_calls", "workspace_claims", "run_events")}

    def original_artifacts(self, request, result):
        return tuple(self.store.read_internal(ArtifactRef(**reference), run_id=self.run["id"])
            for reference in (request["step"]["input_ref"], result["response_ref"], result["continuation_ref"]["artifact"]))

    async def verify_usage(self):
        position = await self.ready_request()
        position = await self.driver.advance(position)
        outcome = await self.gateway.request_once(self.identity, self.prepared_step)
        self.assertEqual(outcome.kind, "accepted", outcome.error_code)
        self.assertEqual(self.checkpoints, [self.prepared_step])
        saved = self.records()
        self.assertEqual(len(saved["model_attempts"]), 1)
        step, attempt = saved["model_steps"][0], saved["model_attempts"][0]
        request, result = loads(attempt["request"]), loads(attempt["result"])
        self.assertEqual(request["step"]["model_profile"]["adapter_version"], ADAPTER_VERSION)
        self.assertEqual((step["status"], attempt["status"], result["status"]), ("completed", "completed", "completed"))
        self.assertEqual(step["accepted_attempt_id"], attempt["id"])
        self.assertTrue(result["response_complete"])
        self.assertEqual(result["finish_reason"], "tool_calls")
        self.assertIsNone(result["error_code"])
        self.assertIsNone(attempt["retry_ref"])
        self.assertIsNone(attempt["retry_at"])
        self.assertIsNotNone(attempt["local_retirement_ref"])
        self.assertEqual(result["usage"]["measurement_quality"], "unknown")
        self.assertIsNone(result["usage"]["input_tokens"])
        self.assertIsNone(result["usage"]["output_tokens"])
        self.assertEqual(attempt["charged_tokens"], attempt["reserved_tokens"])
        self.assertGreater(attempt["charged_tokens"], 20)
        account = saved["budget_accounts"][0]
        self.assertEqual((account["consumed_tokens"], account["reserved_tokens"]), (attempt["reserved_tokens"], 0))
        originals = self.original_artifacts(request, result)
        role, schema, source = self.gateway.decision_source(self.identity, outcome)
        candidate = prepare_generic_role_output(role=role, expected_schema=schema,
            source=source, current_basis=self.basis, request=request, response_ref=result["response_ref"],
            response_bytes=originals[1], known_evidence_ids=frozenset())
        output = decode_tool_candidate(candidate.content)["model_output"]
        self.assertEqual(output["message"]["message"]["tool_calls"], [{
            "provider_call_id": self.provider_call_id, "provider_name": self.provider_name,
            "invocation": {"tool": self.tool, "arguments": self.arguments}}])
        continuation = loads(originals[2])
        self.assertEqual(output["message"]["continuation_ref"], result["continuation_ref"])
        if self.streaming:
            self.assertTrue(continuation["transport"]["terminal_seen"])
            self.assertFalse(continuation["transport"]["truncated"])
            self.assertEqual(self.store.read_internal(ArtifactRef(**continuation["transport"]["raw_ref"]),
                run_id=self.run["id"]), self.response_bytes)
            self.assertTrue(self.wire.closed)
        self.assertEqual(len(saved["model_usage_evidence"]), 1)
        self.assertEqual(len(saved["model_retirements"]), 1)
        self.assertEqual(len(saved["workspace_claims"]), 1)
        self.assertFalse(any(row["type"] == "run.finished" for row in saved["run_events"]))
        for table in ("role_candidates", "role_tool_groups", "role_tool_mappings", "tool_calls"):
            self.assertEqual(saved[table], [], table)
        self.read_file.assert_not_called()

        self.assertTrue((await self.driver.stop_and_drain(timeout=5)).writers_stopped)
        self.assertTrue(await self.gateway.drain(timeout=5))
        self.sources = GenericContextSourceService(self.db, self.store, self.store, catalog=self.native.metadata)
        self.gateway = self.make_gateway()
        self.driver = self.make_driver()
        self.assertEqual(await self.driver.inspect(), position)
        self.assertEqual(self.register_step(), self.prepared_step)
        self.assertEqual(await self.gateway.request_once(self.identity, self.prepared_step), outcome)
        self.assertEqual(self.records(), saved)

        usage = {"input_tokens": 13, "output_tokens": 7, "cached_input_tokens": 8, "measurement_quality": "measured"}
        self.gateway.record_usage(attempt["id"], "billing_fixture_v2", revision=2, usage=usage)
        revised = self.records()
        self.assertEqual(revised["model_attempts"][0]["charged_tokens"], 20)
        self.assertEqual(revised["budget_accounts"][0]["consumed_tokens"], 20)
        self.assertEqual(revised["budget_accounts"][0]["version"], account["version"] + 1)
        self.assertEqual(len(revised["model_usage_evidence"]), 2)
        self.assertEqual(len(revised["run_events"]), len(saved["run_events"]) + 1)
        self.assertEqual(revised["run_events"][-1]["type"], "budget.updated")
        self.assertEqual(revised["model_attempts"][0], {**attempt,
            "charged_tokens": 20, "measurement_quality": "measured",
            "usage": revised["model_usage_evidence"][-1]["usage"]})
        for table in saved.keys() - {"model_attempts", "budget_accounts", "model_usage_evidence", "run_events"}:
            self.assertEqual(revised[table], saved[table], table)
        self.assertTrue(await self.gateway.drain(timeout=5))
        self.gateway = self.make_gateway()
        self.gateway.record_usage(attempt["id"], "billing_fixture_v2", revision=2, usage=usage)
        with self.assertRaises(IdempotencyConflict):
            self.gateway.record_usage(attempt["id"], "billing_fixture_v2", revision=2, usage={**usage, "output_tokens": 8})
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_USAGE_QUALITY_REGRESSION"):
            self.gateway.record_usage(attempt["id"], "billing_fixture_v3", revision=3, usage=result["usage"])
        self.assertEqual(await self.gateway.request_once(self.identity, self.prepared_step), outcome)
        self.assertEqual(self.gateway.decision_source(self.identity, outcome), (role, schema, source))
        self.assertEqual(self.records(), revised)
        self.assertEqual(self.original_artifacts(request, result), originals)
        self.assertEqual((len(self.http_calls), len(self.secret_reads), len(self.http_transports)), (1, 1, 1))
        self.assertEqual([transport.close_count for transport in self.http_transports], [1])
        self.assertTrue((await self.driver.stop_and_drain(timeout=5)).writers_stopped)
        self.assertTrue(await self.gateway.drain(timeout=5))


class LangChainUsageCompositionTests(unittest.IsolatedAsyncioTestCase):
    async def assert_missing_usage(self, provider_id, streaming):
        fixture = _UsageFixture(self, provider_id, streaming)
        await fixture.asyncSetUp()
        await fixture.verify_usage()

    async def test_openai_nonstreaming_preserves_adoption_and_corrects_usage(self):
        await self.assert_missing_usage("openai", False)

    async def test_openai_streaming_preserves_adoption_and_corrects_usage(self):
        await self.assert_missing_usage("openai", True)

    async def test_deepseek_nonstreaming_preserves_adoption_and_corrects_usage(self):
        await self.assert_missing_usage("deepseek", False)

    async def test_deepseek_streaming_preserves_adoption_and_corrects_usage(self):
        await self.assert_missing_usage("deepseek", True)


if __name__ == "__main__":
    unittest.main()
