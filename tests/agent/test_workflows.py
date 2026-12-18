from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from langgraph.graph import START, StateGraph

from devflow.agent.decisions import DecisionSource, ToolDecision
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.model_call import (
    ModelCallState, ModelGraphError, ModelOutcome, ModelRoleRequest,
    PreparedModelStep, compile_model_call_graph,
)
from devflow.agent.tool_cycle import (
    ToolCallState, ToolCycleState, ToolGroup, ToolObservation, compile_tool_cycle_graph,
)
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.runs.graph import GraphIdentity, ResumeIntent
from tests.agent.test_decisions import basis
from tests.agent.test_human import LedgerRuntime, RootState


class WorkflowState(RootState, ModelCallState, ToolCycleState, total=False):
    pass


def compile_workflow_root(saver, child, input_keys, output_keys):
    async def wrapper(state):
        result = await child.ainvoke({key: state[key] for key in input_keys})
        return {key: result[key] for key in output_keys if key in result}

    root = StateGraph(WorkflowState)
    root.add_node("initialize", lambda _: {})
    root.add_node("workflow", wrapper)
    root.add_node("completion_boundary", lambda _: {"boundary_kind": "completion_candidate", "completion": "fixture"})
    root.add_node("completion_gate", lambda _: {"boundary_kind": "boundary"})
    root.add_node("input_sync", lambda _: {})
    root.add_edge(START, "initialize")
    root.add_edge("initialize", "workflow")
    root.add_edge("workflow", "completion_boundary")
    root.add_edge("completion_boundary", "completion_gate")
    root.add_edge("completion_gate", "input_sync")
    root.add_edge("input_sync", "workflow")
    return root.compile(checkpointer=saver, interrupt_after=["initialize", "completion_boundary"], interrupt_before=["completion_gate", "input_sync"])


class ModelRuntimeFixture(LedgerRuntime):
    def __init__(self, path):
        super().__init__(path)
        self.dispatches = 0
        self.allow_retry = False
        self.return_retry = False
        self.current = basis()
        self.wrong_attempt = False

    async def prepare_model_step(self, identity, request):
        self.put("model-step", asdict(request))
        return PreparedModelStep(request.request_id, "model-one", request.role, "artifact-input", "a" * 64)

    async def request_model_once(self, identity, step):
        stored = self.db.execute("SELECT value FROM receipts WHERE key='model-accepted'").fetchone()
        if stored:
            return ModelOutcome(**json.loads(stored[0]))
        self.dispatches += 1
        if self.return_retry and self.dispatches == 1:
            return ModelOutcome(step.model_step_id, "retry_wait", "attempt-one", retry_ref="retry-one", error_code="rate_limit")
        result = ModelOutcome(step.model_step_id, "accepted", "attempt-two" if self.return_retry else "attempt-one", "response-one")
        self.put("model-accepted", asdict(result))
        return result

    async def model_retry_ready(self, identity, step, outcome):
        return self.allow_retry

    async def current_decision_basis(self, identity, step):
        return self.current

    async def load_role_decision(self, identity, outcome):
        source = DecisionSource(basis(), outcome.model_step_id, "wrong-attempt" if self.wrong_attempt else outcome.attempt_id, outcome.response_ref)
        return ToolDecision(source, "group-one")


class ToolRuntimeFixture(LedgerRuntime):
    def __init__(self, path):
        super().__init__(path)
        self.calls = ("call-one", "call-two")
        self.kinds = {}
        self.executed = []
        self.unknown = False
        self.approved = False
        self.invalidate_after_first = False

    async def load_tool_group(self, identity, group_ref):
        return ToolGroup(group_ref, self.calls)

    async def inspect_tool_call(self, identity, group, call_id):
        stored = self.db.execute("SELECT value FROM receipts WHERE key=?", (call_id,)).fetchone()
        if stored:
            result = ToolObservation(**json.loads(stored[0]))
            return ToolCallState(call_id, result.kind, result.evidence_ref)
        kind = self.kinds.get(call_id, "execute")
        if self.invalidate_after_first and self.executed:
            kind = "stale"
        if kind == "approval" and self.approved:
            kind = "execute"
        from devflow.agent.human import WaitRequest
        wait = WaitRequest("approval-request", "approval", "proposal-one", 0, 0) if kind == "approval" else None
        return ToolCallState(call_id, kind, "policy-evidence", wait)

    async def execute_tool_once(self, identity, group, call):
        stored = self.db.execute("SELECT value FROM receipts WHERE key=?", (call.call_id,)).fetchone()
        if stored:
            return ToolObservation(**json.loads(stored[0]))
        self.executed.append(call.call_id)
        observation = ToolObservation(call.call_id, "unknown" if self.unknown else "known", "result-" + call.call_id)
        self.put(call.call_id, asdict(observation))
        return observation

    async def record_tool_denied(self, identity, group, call):
        result = ToolObservation(call.call_id, "known", "denied-" + call.call_id)
        self.put(call.call_id, asdict(result))
        return result

    async def close_tool_group(self, identity, group):
        for call_id in group.call_ids:
            existing = self.db.execute("SELECT value FROM receipts WHERE key=?", (call_id,)).fetchone()
            if existing is None:
                self.put(call_id, asdict(ToolObservation(call_id, "known", "not-executed-" + call_id)))

    async def verify_tool_group(self, identity, group):
        for call_id in group.call_ids:
            existing = self.db.execute("SELECT value FROM receipts WHERE key=?", (call_id,)).fetchone()
            if existing is None or json.loads(existing[0])["kind"] != "known":
                raise ValueError("Incomplete fixture tool group")
        return "group-evidence"


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "checkpoints.db"
        self.ledger = Path(self.directory.name) / "ledger.db"
        self.identity = GraphIdentity("run-1", "thread-1", 1, "workflow-candidate.v1", 1)
        self.runtime = None

    def tearDown(self):
        if self.runtime is not None:
            self.runtime.close()
        self.directory.cleanup()

    def initial(self, **extra):
        return {"identity": asdict(self.identity), "input_cursor": {"applied_input_seq": 0, "context_revision": 0}, **extra}

    def model_driver(self, saver):
        graph = compile_workflow_root(saver, compile_model_call_graph(self.runtime), ("identity", "model_request"), ("model_step", "model_outcome"))
        return DurableGraphAdapter(graph, saver, self.identity)

    def tool_driver(self, saver):
        graph = compile_workflow_root(saver, compile_tool_cycle_graph(self.runtime, max_calls=8), ("identity", "group_ref"), ("tool_cycle_result", "group_evidence_ref", "wait_consumption"))
        return DurableGraphAdapter(graph, saver, self.identity)

    async def finish(self, driver, position, limit=30):
        for _ in range(limit):
            if position.kind == "completion_candidate":
                return position
            self.assertFalse(position.waits)
            position = await driver.advance(position)
        self.fail("Workflow did not reach its bounded output")

    async def test_model_prepare_and_each_retry_yield_without_sleep(self):
        self.runtime = ModelRuntimeFixture(self.ledger)
        self.runtime.return_retry = True
        async with open_checkpoint_store(self.path) as saver:
            driver = self.model_driver(saver)
            position = await driver.start(self.initial(model_request=asdict(ModelRoleRequest("request-one", "actor", "purpose-one"))))
            position = await driver.advance(position)
            self.assertEqual(self.runtime.dispatches, 0)
            position = await driver.advance(position)
            self.assertEqual(self.runtime.dispatches, 1)
            for _ in range(4):
                position = await driver.advance(position)
                self.assertEqual(self.runtime.dispatches, 1)
            self.runtime.allow_retry = True
            await self.finish(driver, position)
            self.assertEqual(self.runtime.dispatches, 2)

    async def test_adopted_result_survives_restart_without_regeneration(self):
        self.runtime = ModelRuntimeFixture(self.ledger)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.model_driver(saver)
            position = await driver.start(self.initial(model_request=asdict(ModelRoleRequest("request-one", "actor", "purpose-one"))))
            position = await driver.advance(position)
            accepted = await driver.advance(position)
            self.assertEqual(self.runtime.dispatches, 1)
            await driver.stop_and_drain(timeout=1)
        self.runtime.close()
        self.runtime = ModelRuntimeFixture(self.ledger)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.model_driver(saver)
            self.assertEqual(await driver.inspect(), accepted)
            await self.finish(driver, accepted)
            self.assertEqual(self.runtime.dispatches, 0)

    async def test_wrong_attempt_decision_cannot_escape_model_graph(self):
        self.runtime = ModelRuntimeFixture(self.ledger)
        self.runtime.wrong_attempt = True
        async with open_checkpoint_store(self.path) as saver:
            driver = self.model_driver(saver)
            position = await driver.start(self.initial(model_request=asdict(ModelRoleRequest("request-one", "actor", "purpose-one"))))
            with self.assertRaisesRegex(ModelGraphError, "adopted model attempt"):
                await self.finish(driver, position)

    async def test_source_invalidation_after_adoption_returns_stale(self):
        self.runtime = ModelRuntimeFixture(self.ledger)
        self.runtime.current = replace(self.runtime.current, sources=replace(
            self.runtime.current.sources, source_validity_digest="f" * 64,
        ))
        async with open_checkpoint_store(self.path) as saver:
            driver = self.model_driver(saver)
            position = await driver.start(self.initial(model_request=asdict(ModelRoleRequest("request-one", "actor", "purpose-one"))))
            await self.finish(driver, position)
            state = (await driver.graph.aget_state(driver.config)).values
            self.assertEqual(state["model_outcome"]["kind"], "stale")
            self.assertEqual(self.runtime.dispatches, 1)

    async def test_tools_are_serial_and_known_results_are_reused(self):
        self.runtime = ToolRuntimeFixture(self.ledger)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.tool_driver(saver)
            position = await driver.start(self.initial(group_ref="group-one"))
            ready = await driver.advance(position)
            self.assertEqual(self.runtime.executed, [])
            first_done = await driver.advance(ready)
            self.assertEqual(self.runtime.executed, ["call-one"])
            second_ready = await driver.advance(first_done)
            self.assertEqual(self.runtime.executed, ["call-one"])
            group = ToolGroup("group-one", self.runtime.calls)
            # The Gateway committed before the graph wrote its next checkpoint.
            await self.runtime.execute_tool_once(self.identity, group, ToolCallState("call-two", "execute", "policy-evidence"))
            self.assertEqual(self.runtime.executed, ["call-one", "call-two"])
            await driver.stop_and_drain(timeout=1)
        self.runtime.close()
        self.runtime = ToolRuntimeFixture(self.ledger)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.tool_driver(saver)
            self.assertEqual(await driver.inspect(), second_ready)
            await self.finish(driver, second_ready)
            self.assertEqual(self.runtime.executed, [])
            self.assertEqual((await driver.graph.aget_state(driver.config)).values["tool_cycle_result"], "ready")

    async def test_unknown_tool_side_effect_stops_group_without_replay(self):
        self.runtime = ToolRuntimeFixture(self.ledger)
        self.runtime.unknown = True
        async with open_checkpoint_store(self.path) as saver:
            driver = self.tool_driver(saver)
            await self.finish(driver, await driver.start(self.initial(group_ref="group-one")))
            self.assertEqual(self.runtime.executed, ["call-one"])
            state = (await driver.graph.aget_state(driver.config)).values
            self.assertEqual(state["tool_cycle_result"], "recovery_required")
            self.assertNotIn("group_evidence_ref", state)

    async def test_stale_remaining_calls_close_before_input_sync(self):
        self.runtime = ToolRuntimeFixture(self.ledger)
        self.runtime.invalidate_after_first = True
        async with open_checkpoint_store(self.path) as saver:
            driver = self.tool_driver(saver)
            await self.finish(driver, await driver.start(self.initial(group_ref="group-one")))
            self.assertEqual(self.runtime.executed, ["call-one"])
            state = (await driver.graph.aget_state(driver.config)).values
            self.assertEqual(state["tool_cycle_result"], "needs_sync")
            self.assertEqual(state["group_evidence_ref"], "group-evidence")

    async def test_denial_is_a_known_observation_without_execution(self):
        self.runtime = ToolRuntimeFixture(self.ledger)
        self.runtime.kinds["call-one"] = "denied"
        async with open_checkpoint_store(self.path) as saver:
            driver = self.tool_driver(saver)
            await self.finish(driver, await driver.start(self.initial(group_ref="group-one")))
            self.assertEqual(self.runtime.executed, ["call-two"])

    async def test_approval_uses_real_wait_and_rechecks_call_after_consumption(self):
        self.runtime = ToolRuntimeFixture(self.ledger)
        self.runtime.calls = ("call-one",)
        self.runtime.kinds["call-one"] = "approval"
        async with open_checkpoint_store(self.path) as saver:
            driver = self.tool_driver(saver)
            position = await driver.start(self.initial(group_ref="group-one"))
            for _ in range(10):
                position = await driver.advance(position)
                if position.waits:
                    break
            self.assertTrue(position.waits)
            self.assertEqual(self.runtime.executed, [])
            consumed = await driver.resume(position, ResumeIntent("approved-one", position.waits[0], "decision", "approval-result"))
            self.runtime.confirm(await driver.inspect_wait(self.runtime.binding))
            self.runtime.approved = True
            await self.finish(driver, consumed)
            self.assertEqual(self.runtime.executed, ["call-one"])


if __name__ == "__main__":
    unittest.main()
