"""Original partial SSE retry through the retained logical Run driver.

Run creation and startup profile loading retain A's explicit SQL fixture.
Graph/role origins, retry decisions, ChatModels, accounting and termination use
the actual services. HTTP is offline; this is not public generation or recovery.
"""

import asyncio
from dataclasses import asdict
from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from contracts.accounting_events_v1 import encode_accounting_event
from contracts.model_attempt_v1 import validate_attempt_result
from contracts.validation import loads
from devflow.agent.graph_documents import decode_graph_document
from devflow.runtime.model_retry import ModelRetryService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.runs.graph import GraphPosition
from devflow.agent.state.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.tools.validation import canonical_bytes
from tests.models.streaming_fixtures import WireStream, event
from tests.runtime import test_logical_preparation as preparation_support
from tests.runtime import test_loop_run_driver as support
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


setUpModule = support.setUpModule


class _ObservedTransport(httpx.MockTransport):
    def __init__(self, handler):
        super().__init__(handler)
        self.closes = 0

    async def aclose(self):
        self.closes += 1
        await super().aclose()


class LogicalStreamRetryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.h = support.LoopRunDriverTests()
        self.h.addCleanup, self.h.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        insert = preparation_support.insert_loop_run
        create = preparation_support.FrozenModelDispatchSpec.create

        def one_slot(*args, **kwargs):
            return insert(*args, **(kwargs | {"max_loops": 1}))

        def streaming_spec(**kwargs):
            return create(**(kwargs | {"streaming": True}))

        def transport(fixture, spec):
            instance = _ObservedTransport(lambda request: fixture.response(spec, request))
            fixture.transports.append(instance)
            return instance

        # Only the fixture's local preparation bindings select these variants.
        # Immutable production records and dispatch constructors are not patched.
        with patch.object(preparation_support, "insert_loop_run", one_slot), \
                patch.object(preparation_support, "FrozenModelDispatchSpec",
                             SimpleNamespace(create=streaming_spec)), \
                patch.object(AgentRuntimeFixture, "http_transport", transport):
            self.h.setUp()
        self.f = self.h.f
        self.f.streaming = True
        self.wires, self.calls = [], []
        self.retry_facts = None
        self.inspections = 0
        self.assertTrue(all(spec.document()["streaming"] for spec in self.f.specs))

        original_response = self.f.response

        def response(spec, request):
            self.calls.append(request)
            self.assertEqual(spec.document()["role"], "planner")
            if len(self.calls) == 1:
                self.f.requests.append(("planner", request))
                frames = [event({"type": "response.created", "sequence_number": 0,
                    "response": {"id": "partial_planner", "model": "offline",
                                 "status": "in_progress", "output": []}}, "response.created"),
                    event({"type": "response.output_text.delta", "sequence_number": 1,
                        "output_index": 0, "content_index": 0, "item_id": "partial_message", "logprobs": [],
                        "delta": '{"kind":"plan_proposal","steps":['}, "response.output_text.delta")]
                result = httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                        stream=WireStream(frames))
            else:
                result = original_response(spec, request)
            self.wires.append(result.stream)
            return result

        # The original dispatch retains the fixture-supplied transport factory.
        self.f.response = response

    async def asyncSetUp(self):
        self.h.cleanup = self.cleanup
        await self.h.asyncSetUp()
        f = self.f
        f.scheduler.clock = lambda: f.now
        f.gateway.clock = lambda: f.now
        f.gateway._jitter = lambda: 0
        f.runtime.model_retries._checkpoint = f.coordinator.verify_model_retry
        inspect = f.coordinator.inspect_stopped_boundary

        async def observed_boundary(position):
            facts = await inspect(position)
            self.inspections += 1
            if facts.model_retry is not None:
                self.retry_facts = facts
            return facts

        f.coordinator.inspect_stopped_boundary = observed_boundary

    async def cleanup(self):
        try:
            if self.h.pump._task is not None:
                self.assertTrue(await self.h.pump.stop_and_drain(timeout=60))
        finally:
            await self.f.close_graph()

    def receipts(self):
        return [row for row in self.f.rows("command_receipts")
                if row["scope"].startswith("model_retry:")]

    def read_artifact(self, reference):
        f = self.f
        with f.db.snapshot() as db:
            row = db.execute("SELECT run_id,content_hash,size,classification FROM artifacts WHERE id=?",
                             (reference["artifact_id"],)).fetchone()
        self.assertEqual(tuple(row), (f.identity.run_id, reference["sha256"],
                                     reference["size_bytes"], "restricted_raw"))
        return f.store.read_internal(ArtifactRef(**reference), run_id=f.identity.run_id)

    async def test_partial_planner_retries_original_step_at_last_logical_slot(self):
        f = self.f
        with patch.object(f.runtime, "loop_snapshot", side_effect=AssertionError("Old loop policy")), \
                patch.object(f.gateway, "retry_ready", side_effect=AssertionError("Old retry polling")):
            self.h.start()
            await self.h.until(lambda: self.h.pump.phase == "retry_wait" and len(self.receipts()) == 1)
            pump_task, watcher_task = self.h.pump._task, self.h.pump.supervisor._task
            facts = self.retry_facts
            self.assertIsNotNone(facts)
            self.assertEqual(facts.position, self.h.pump.position)
            retry = facts.model_retry
            self.assertIsNotNone(retry)
            self.assertEqual(facts.position.tasks[-1].node, "retry_gate")
            self.assertEqual(retry.outcome.error_code, "MODEL_STREAM_INCOMPLETE")
            original = f.rows("model_attempts")[0]
            request, result = loads(original["request"]), loads(original["result"])
            validate_attempt_result(result, request=request)
            self.assertEqual((result["status"], result["response_complete"], result["continuation_ref"]),
                             ("failed", False, None))
            self.assertEqual(result["contract_version"], "model-attempt.v1")
            self.assertEqual(result["error_code"], retry.outcome.error_code)
            self.assertEqual(original["id"], retry.outcome.attempt_id)
            self.assertTrue(original["local_retirement_ref"])
            self.assertEqual(original["charged_tokens"], original["reserved_tokens"])
            self.assertEqual(result["usage"]["measurement_quality"], "unknown")
            partial_bytes = self.read_artifact(result["response_ref"])
            partial = loads(partial_bytes)
            self.assertNotIn("message", partial)
            raw_ref = partial["transport"]["raw_ref"]
            raw = self.read_artifact(raw_ref)
            self.assertEqual(raw, b"".join(self.wires[0].frames))
            self.assertIn(b"response.output_text.delta", raw)
            self.assertTrue(self.wires[0].closed)
            self.assertEqual(f.transports[0].closes, 1)
            self.assertEqual((f.rows("role_candidates"), f.rows("agent_plans"),
                              f.rows("model_replay_sources"), f.rows("tool_calls")), ([], [], [], []))
            with self.assertRaisesRegex(AdmissionDenied, "MODEL_RESPONSE_NOT_ADOPTED"):
                f.gateway.decision_source(f.identity, retry.outcome)
            self.assertEqual(f.accounting()["consumed"]["logical_steps"], 1)
            self.assertEqual(f.accounting()["consumed"]["model_attempts"], 1)
            self.assertEqual(f.accounting()["reserved"], {"tokens": 0, "active_seconds": 0})
            self.assertEqual((len(self.calls), len(f.credential_reads)), (1, 1))

            before = self.receipts(), await f.checkpoint_rows(), f.accounting()
            rebuilt = ModelRetryService(f.gateway, f.sources)
            self.assertFalse(rebuilt.should_advance(facts.position, retry.step, retry.outcome))
            inspections = self.inspections
            self.h.pump.notify()
            await self.h.until(lambda: self.inspections > inspections)
            self.assertEqual((self.receipts(), await f.checkpoint_rows(), f.accounting()), before)
            f.now = datetime.fromisoformat(original["retry_at"].replace("Z", "+00:00"))
            with patch.object(f.runtime, "_build", side_effect=AssertionError("Rebuilt original context")):
                self.h.pump.notify()
                outcome = await asyncio.wait_for(self.h.pump.wait(), 180)

        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        self.assertEqual(outcome.position.next_nodes, ("loop_limit_gate",))
        self.assertIs(self.h.pump._task, pump_task)
        self.assertIs(self.h.pump.supervisor._task, watcher_task)
        await asyncio.wait_for(self.h.pump.supervisor.wait(), 5)
        attempts = f.rows("model_attempts")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0], original)
        accepted_request, accepted_result = loads(attempts[1]["request"]), loads(attempts[1]["result"])
        validate_attempt_result(accepted_result, request=accepted_request)
        self.assertEqual([row["attempt_no"] for row in attempts], [1, 2])
        self.assertEqual(attempts[1]["model_step_id"], original["model_step_id"])
        for key in ("input_ref", "input_hash", "context", "model_step_id"):
            self.assertEqual(accepted_request["step"][key], request["step"][key])
        self.assertGreater(accepted_request["step"]["expected_step_version"], request["step"]["expected_step_version"])
        self.assertEqual((accepted_result["status"], accepted_result["response_complete"]), ("completed", True))
        self.assertEqual(attempts[1]["charged_tokens"], 20)
        self.assertTrue(attempts[1]["local_retirement_ref"])
        self.assertEqual(self.calls[0].content, self.calls[1].content)
        self.assertTrue(loads(self.calls[0].content)["stream"])
        self.assertEqual([role for role, _ in f.requests], ["planner", "planner"])
        self.assertEqual((len(self.calls), len(f.credential_reads)), (2, 2))
        self.assertEqual([transport.closes for transport in f.transports], [1, 1])
        self.assertTrue(all(wire.closed for wire in self.wires))
        self.assertEqual(self.read_artifact(result["response_ref"]), partial_bytes)
        self.assertEqual(self.read_artifact(raw_ref), raw)
        decisions = [loads(row["response_body"]) for row in self.receipts()]
        self.assertEqual([value["resolution"]["disposition"] for value in decisions], ["wait", "ready"])
        self.assertEqual(decisions[0]["facts"], decisions[1]["facts"])
        self.assertEqual(decisions[0]["request"]["outcome"], decisions[1]["request"]["outcome"])
        segments = f.rows("graph_segments")
        for decision in decisions:
            self.assertEqual(decision["request"]["identity"], asdict(f.identity))
            self.assertEqual(decision["request"]["step"], asdict(retry.step))
            self.assertEqual(decision["request"]["outcome"], asdict(retry.outcome))
            origin = decision["request"]["origin"]
            position = decode_graph_document(canonical_bytes(origin), expected_type=GraphPosition,
                                             expected_identity=f.identity)
            self.assertEqual(position.tasks[-1].node, "retry_gate")
            self.assertEqual(sum(row["operation"] == "advance" and row["status"] == "settled"
                and loads(row["request"])["expected"] == origin for row in segments), 1)
        self.assertNotEqual(decisions[0]["request"]["origin"], decisions[1]["request"]["origin"])
        self.assertEqual([row["kind"] for row in f.rows("role_candidates")], ["plan_proposal"])
        self.assertEqual(f.rows("role_candidates")[0]["attempt_id"], attempts[1]["id"])
        self.assertEqual(len(f.rows("agent_plans")), 1)
        self.assertEqual(len(f.rows("model_steps")), 1)
        prepared, limit = f.preparations()
        self.assertIsInstance(prepared, PreparedLogicalModel)
        self.assertIsInstance(limit, ModelLoopLimit)
        self.assertEqual((prepared.ordinal, limit.consumed_loops, limit.max_loops), (1, 1, 1))
        self.assertEqual(limit.request.role, "actor")
        account = f.accounting()
        self.assertEqual((account["consumed"]["logical_steps"], account["consumed"]["model_attempts"],
                          account["consumed"]["tokens"]), (1, 2, original["charged_tokens"] + 20))
        self.assertEqual(account["reserved"], {"tokens": 0, "active_seconds": 0})
        self.assertTrue(all(row["status"] == "settled" for row in segments))
        self.assertEqual(f.rows("workspace_claims"), [])
        events = f.rows("run_events")
        finished = [loads(row["payload"]) for row in events if row["type"] == "run.finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual((finished[0]["status"], finished[0]["validation_status"]), ("failed", "not_run"))
        for row in events:
            self.assertNotEqual(row["type"], "budget.updated")
            if row["type"] == "accounting.updated":
                encode_accounting_event({**{key: row[key] for key in (
                    "schema_version", "type", "run_id", "seq", "run_version", "occurred_at")},
                    "payload": loads(row["payload"])})
        before = f.rows("command_receipts"), f.rows("run_events"), await f.checkpoint_rows(), f.accounting()
        self.assertEqual(await self.h.pump.wait(), outcome)
        self.assertEqual((f.rows("command_receipts"), f.rows("run_events"),
                          await f.checkpoint_rows(), f.accounting()), before)


if __name__ == "__main__":
    unittest.main()
