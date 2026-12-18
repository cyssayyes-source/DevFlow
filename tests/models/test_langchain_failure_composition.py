"""ChatModel partial calls retain original Gateway retry and cleanup facts.

Uses A57's real source/dispatch fixture with a small persistent ModelCall root.
This does not claim full AgentExecutionOwner or public generation acceptance.
"""

import asyncio
from dataclasses import asdict
import unittest

import httpx

from contracts.validation import loads
from devflow.agent.graph_adapter import GraphConflict
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION, LangChainTransport
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.runtime.sources_v2 import GenericContextSourceService
from tests.integration.test_langchain_dispatch import _LangChainFixture
from tests.models.streaming_fixtures import WireStream
from tests.models.test_facade_partial_tools import PartialToolContract
from tests.models.test_owned_graph_stop import CountedTransport


class _HeldCloseStream(WireStream):
    def __init__(self, frames, entered, release):
        super().__init__(frames)
        self.close_entered, self.close_release = entered, release

    async def aclose(self):
        self.close_entered.set()
        await self.close_release.wait()
        await super().aclose()


class _FailureFixture(_LangChainFixture):
    provider_name = "read_note"
    arguments = {"path": "hello.txt", "start_line": 1, "max_lines": 20}

    def __init__(self, case, provider_id, *, length_limited, delay_close=False):
        super().__init__(case, provider_id, True)
        self.length_limited, self.delay_close = length_limited, delay_close
        self.requests, self.checkpoints = [], []
        self.actor_wire = None
        self.close_entered, self.close_release = asyncio.Event(), asyncio.Event()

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
        self.assertEqual(measurement.request_bytes, len(request.content))
        self.http_calls.append(request)
        response = PartialToolContract.response(self, self.spec, request)
        if self.delay_close:
            self.actor_wire = _HeldCloseStream(self.actor_wire.frames, self.close_entered, self.close_release)
            response = httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=self.actor_wire)
        return response

    async def ready_request(self):
        await self.prepare_request()
        self.prepared_step = self.register_step()
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "checkpoints.sqlite3"))
        self.driver = self.make_driver()
        position = await self.driver.start({"identity": asdict(self.identity),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            "model_request": asdict(ModelRoleRequest(self.prepared_step.request_id, "actor", "partial-tools"))})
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

    async def verify_failed_boundary(self, position):
        self.assertEqual(position.tasks[-1].node, "retry_gate")
        self.assertEqual(self.checkpoints, [self.prepared_step])
        saved = self.records()
        self.assertEqual(len(saved["model_attempts"]), 1)
        attempt, step = saved["model_attempts"][0], saved["model_steps"][0]
        request, result = loads(attempt["request"]), loads(attempt["result"])
        self.assertEqual(request["step"]["model_profile"]["adapter_version"], ADAPTER_VERSION)
        self.assertEqual(attempt["status"], "failed")
        self.assertEqual(step["status"], "retry_wait")
        self.assertIsNone(step["accepted_attempt_id"])
        self.assertIsNone(step["current_attempt_id"])
        for field in ("local_retirement_ref", "retry_at", "retry_ref"):
            self.assertIsNotNone(attempt[field], field)
        self.assertFalse(result["response_complete"])
        self.assertIsNone(result["continuation_ref"])
        self.assertEqual(result["error_code"],
            "MODEL_RESPONSE_INCOMPLETE" if self.length_limited else "MODEL_STREAM_INCOMPLETE")
        evidence = loads(self.store.read_internal(ArtifactRef(**result["response_ref"]), run_id=self.run["id"]))
        self.assertNotIn("message", evidence)
        self.assertEqual(evidence["transport"]["terminal_seen"], self.length_limited)
        self.assertEqual(self.store.read_internal(ArtifactRef(**evidence["transport"]["raw_ref"]),
            run_id=self.run["id"]), b"".join(self.actor_wire.frames))
        self.assertEqual(result["usage"]["measurement_quality"], "measured" if self.length_limited else "unknown")
        charged = 20 if self.length_limited else attempt["reserved_tokens"]
        self.assertEqual(attempt["charged_tokens"], charged)
        account = saved["budget_accounts"][0]
        self.assertEqual((account["consumed_tokens"], account["reserved_tokens"]), (charged, 0))
        for table in ("role_candidates", "role_tool_groups", "role_tool_mappings", "tool_calls"):
            self.assertEqual(saved[table], [], table)
        self.assertEqual((len(saved["model_usage_evidence"]), len(saved["model_retirements"]),
                          len(saved["workspace_claims"])), (1, 1, 1))
        self.assertFalse(any(row["type"] == "run.finished" for row in saved["run_events"]))
        self.assertTrue(self.actor_wire.closed)
        self.assertEqual([transport.close_count for transport in self.http_transports], [1])
        self.read_file.assert_not_called()
        self.assertTrue((await self.driver.stop_and_drain(timeout=5)).writers_stopped)
        facts = await self.driver.inspect_stopped_boundary(position)
        self.assertEqual(facts.model_retry.step, self.prepared_step)
        self.assertEqual(facts.model_retry.outcome.attempt_id, attempt["id"])
        self.assertEqual(facts.model_retry.outcome.retry_ref, attempt["retry_ref"])
        with self.assertRaisesRegex(AdmissionDenied, "MODEL_RESPONSE_NOT_ADOPTED"):
            self.gateway.decision_source(self.identity, facts.model_retry.outcome)
        self.assertTrue(await self.gateway.drain(timeout=5))
        self.sources = GenericContextSourceService(self.db, self.store, self.store, catalog=self.native.metadata)
        self.gateway = self.make_gateway()
        self.driver = self.make_driver()
        self.assertEqual(await self.driver.inspect(), position)
        self.assertFalse(self.gateway.retry_ready(self.identity, self.prepared_step, facts.model_retry.outcome))
        next_position = await self.driver.advance(position)
        self.assertEqual(next_position.tasks[-1].node, "retry_gate")
        self.assertNotEqual(next_position, position)
        self.assertTrue((await self.driver.stop_and_drain(timeout=5)).writers_stopped)
        retried = await self.driver.inspect_stopped_boundary(next_position)
        self.assertEqual(retried.model_retry.outcome, facts.model_retry.outcome)
        self.assertEqual(self.records(), saved)
        self.assertEqual((len(self.http_calls), len(self.secret_reads), len(self.http_transports)), (1, 1, 1))
        self.assertEqual([transport.close_count for transport in self.http_transports], [1])


class LangChainFailureCompositionTests(unittest.IsolatedAsyncioTestCase):
    async def assert_partial(self, provider_id, *, length_limited):
        fixture = _FailureFixture(self, provider_id, length_limited=length_limited)
        await fixture.asyncSetUp()
        position = await fixture.ready_request()
        await fixture.verify_failed_boundary(await fixture.driver.advance(position))

    async def test_openai_length_limited_tool_call_is_not_adopted(self):
        await self.assert_partial("openai", length_limited=True)

    async def test_deepseek_length_limited_tool_call_is_not_adopted(self):
        await self.assert_partial("deepseek", length_limited=True)

    async def test_openai_complete_arguments_without_terminal_are_not_adopted(self):
        await self.assert_partial("openai", length_limited=False)

    async def test_deepseek_complete_arguments_without_terminal_are_not_adopted(self):
        await self.assert_partial("deepseek", length_limited=False)

    async def assert_cancelled_waiter_retains_original_close(self, provider_id):
        fixture = _FailureFixture(self, provider_id, length_limited=True, delay_close=True)
        await fixture.asyncSetUp()
        position = await fixture.ready_request()
        waiter = asyncio.create_task(fixture.driver.advance(position))
        try:
            await asyncio.wait_for(fixture.close_entered.wait(), timeout=10)
            original_task = fixture.driver._active
            self.assertIsNotNone(original_task)
            self.assertFalse(original_task.done())
            self.assertFalse(waiter.done())
            pending = fixture.records()
            attempt = pending["model_attempts"][0]
            for field in ("local_retirement_ref", "retry_at", "retry_ref"):
                self.assertIsNone(attempt[field], field)
            self.assertEqual(pending["model_retirements"], [])
            self.assertEqual(pending["model_usage_evidence"], [])
            self.assertGreater(pending["budget_accounts"][0]["reserved_tokens"], 0)
            self.assertEqual(len(pending["workspace_claims"]), 1)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            self.assertIs(fixture.driver._active, original_task)
            self.assertFalse(original_task.done())
            drain = await fixture.driver.stop_and_drain(timeout=0)
            self.assertFalse(drain.driver_stopped)
            self.assertFalse(drain.writers_stopped)
            self.assertFalse(await fixture.gateway.drain(timeout=0))
            self.assertEqual(fixture.records(), pending)
            self.assertFalse(fixture.actor_wire.closed)
        finally:
            fixture.close_release.set()
            await asyncio.gather(waiter, return_exceptions=True)
            if fixture.driver._active is not None:
                await asyncio.shield(fixture.driver._active)
        await fixture.verify_failed_boundary(await fixture.driver.inspect())

    async def test_openai_cancelled_waiter_keeps_original_cleanup_and_charge(self):
        await self.assert_cancelled_waiter_retains_original_close("openai")

    async def test_deepseek_cancelled_waiter_keeps_original_cleanup_and_charge(self):
        await self.assert_cancelled_waiter_retains_original_close("deepseek")


if __name__ == "__main__":
    unittest.main()
