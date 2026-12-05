from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from devflow.agent.decisions import (
    AcceptanceCriterion, AcceptStep, DecisionSource, FinalReport, LoopEvent,
    LoopPolicy, LoopState, PlanDocument, PlanPointer, PlanProposal,
    PlanRequirements, PlanStep, StepCandidate, ToolDecision,
)
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.model_call import ModelOutcome, ModelRoleRequest, PreparedModelStep
from devflow.agent.run_graph import (
    AcceptanceEvidence, ObservationProgress, PlanSnapshot, RunGraphError,
    compile_run_graph, select_ready_step,
)
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.graph import GraphIdentity, InputBatch
from tests.agent.test_decisions import basis
from tests.agent.test_workflows import ToolRuntimeFixture


class AgentRuntimeFixture(ToolRuntimeFixture):
    """Deterministic model fixture plus a durable counter/acceptance ledger."""

    def __init__(self, path):
        super().__init__(path)
        self.criterion = AcceptanceCriterion("regression", "machine", "requirement-test")
        self.requirements = PlanRequirements(frozenset({"goal"}), (self.criterion,), frozenset({"preserve"}), frozenset({"read"}), 4)
        self.plan = PlanDocument(PlanPointer("plan-one", 1), basis(), (PlanStep(
            "step-one", 1, "Inspect and verify", ("goal",), (), True,
            (self.criterion,), frozenset({"preserve"}), frozenset({"read"}),
        ),))
        self.policy = LoopPolicy("policy-one", 1, 30, 4, 2, 2, 2, 2, 2)
        self.roles = {}
        self.decisions = {}
        self.model_requests = []
        self.acceptances = 0
        self.valid_evidence = True
        self.confirmed_cursor = {"applied_input_seq": 0, "context_revision": 0}
        self.staged = 0

    async def require_confirmed_inputs(self, identity, cursor, batch):
        return "ready" if cursor == self.confirmed_cursor else "pending"

    def current_basis(self):
        return replace(basis(), **self.confirmed_cursor)

    async def plan_snapshot(self, identity):
        exists = self.db.execute("SELECT value FROM receipts WHERE key='plan'").fetchone()
        accepted = self.db.execute("SELECT value FROM receipts WHERE key='accepted-step'").fetchone()
        return PlanSnapshot(self.plan if exists else None, self.requirements, self.current_basis(), frozenset({"step-one"}) if accepted else frozenset())

    async def prepare_role_request(self, identity, role, trigger_ref, step_id):
        key = hashlib.sha256((role + ":" + trigger_ref).encode()).hexdigest()
        self.roles[key] = (role, step_id)
        self.put("role:" + key, [role, step_id])
        return ModelRoleRequest(key, role, trigger_ref)

    async def prepare_model_step(self, identity, request):
        return PreparedModelStep(request.request_id, request.request_id, request.role, "input-" + request.request_id, "a" * 64)

    async def current_decision_basis(self, identity, step):
        role, step_id = json.loads(self.db.execute("SELECT value FROM receipts WHERE key=?", ("role:" + step.request_id,)).fetchone()[0])
        return replace(self.current_basis(), plan=self.plan.pointer, step_id=step_id) if role != "planner" else self.current_basis()

    async def request_model_once(self, identity, step):
        existing = self.db.execute("SELECT value FROM receipts WHERE key=?", ("model:" + step.model_step_id,)).fetchone()
        if existing:
            return ModelOutcome(**json.loads(existing[0]))
        self.model_requests.append(step.role)
        outcome = ModelOutcome(step.model_step_id, "accepted", "attempt-" + step.model_step_id, "response-" + step.model_step_id)
        source = DecisionSource(await self.current_decision_basis(identity, step), step.model_step_id, outcome.attempt_id, outcome.response_ref)
        if step.role == "planner":
            decision = PlanProposal(source, "proposal-one")
        elif step.role == "actor":
            complete = self.db.execute("SELECT value FROM receipts WHERE key='call-two'").fetchone()
            decision = StepCandidate(source, "candidate-one") if complete else ToolDecision(source, "group-one")
        elif step.role == "evaluator":
            decision = AcceptStep(source, "acceptance-one")
        else:
            decision = FinalReport(source, "report-one")
        self.decisions[outcome.response_ref] = decision
        self.put("model:" + step.model_step_id, asdict(outcome))
        return outcome

    async def model_retry_ready(self, identity, step, outcome):
        raise AssertionError("No retry expected")

    async def load_role_decision(self, identity, outcome):
        return self.decisions[outcome.response_ref]

    async def load_plan_proposal(self, identity, decision):
        self.plan = replace(self.plan, basis=self.current_basis())
        return self.plan

    async def accept_plan(self, identity, decision, plan):
        self.put("plan", asdict(plan.pointer))
        return "accepted-plan-one"

    async def prepare_question(self, identity, decision):
        raise AssertionError("No question expected")

    async def acceptance_evidence(self, identity, decision):
        return (AcceptanceEvidence("regression", "machine", "passed" if self.valid_evidence else "failed", True, "evidence-test"),)

    async def accept_step(self, identity, decision):
        self.acceptances += 1
        self.put("accepted-step", "step-one")
        return "accepted-step-one"

    async def record_replan(self, identity, decision):
        raise AssertionError("No replan expected")

    async def completion_ready(self, identity):
        return self.db.execute("SELECT 1 FROM receipts WHERE key='accepted-step'").fetchone() is not None

    async def stage_completion(self, identity, decision):
        self.staged += 1
        self.put("completion", decision.report_ref)
        return "completion-one"

    async def loop_snapshot(self, identity):
        existing = self.db.execute("SELECT value FROM receipts WHERE key='loop'").fetchone()
        if existing is None:
            return LoopState(identity.run_id, self.policy.policy_id, self.policy.version), self.policy
        raw = json.loads(existing[0])
        return LoopState(raw["run_id"], raw["policy_id"], raw["policy_version"], tuple(LoopEvent(**item) for item in raw["events"])), self.policy

    async def persist_loop_update(self, identity, previous, update):
        current, _ = await self.loop_snapshot(identity)
        if current != previous:
            raise ValueError("Counter CAS failed")
        with self.db:
            self.db.execute("INSERT INTO receipts VALUES ('loop', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(asdict(update.state)),))

    async def observation_progress(self, identity, group_ref, evidence_ref):
        return ObservationProgress("a" * 64, "b" * 64, "c" * 64)


class PlanSelectionTests(unittest.TestCase):
    def test_candidate_agent_ports_import_without_graph_or_sdk_dependencies(self):
        result = subprocess.run([
            sys.executable, "-c",
            "import sys; import devflow.runtime.ports.agent; "
            "assert not any(name.split('.')[0] in {'langgraph', 'langchain_core', 'openai'} for name in sys.modules)",
        ], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_required_dependency_is_selected_before_ordinal_and_optional_steps(self):
        required = AcceptanceCriterion("test", "machine", "req-test")
        requirements = PlanRequirements(frozenset({"goal"}), (required,), frozenset(), frozenset(), 5)
        investigate = PlanStep("inspect", 4, "Inspect", ("goal",), (), False, (required,), frozenset(), frozenset())
        fix = replace(investigate, step_id="fix", ordinal=1, depends_on=("inspect",), required=True)
        optional = replace(investigate, step_id="optional", ordinal=0)
        plan = PlanDocument(PlanPointer("plan", 1), basis(), (fix, optional, investigate))
        snapshot = PlanSnapshot(plan, requirements, basis(), frozenset())
        self.assertEqual(select_ready_step(snapshot), "inspect")
        self.assertEqual(select_ready_step(replace(snapshot, accepted_step_ids=frozenset({"inspect"}))), "fix")
        self.assertIsNone(select_ready_step(replace(snapshot, accepted_step_ids=frozenset({"inspect", "fix"}))))
        with self.assertRaises(RunGraphError):
            select_ready_step(replace(snapshot, accepted_step_ids=frozenset({"fix"})))


class RunGraphTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "graph.db"
        self.runtime = AgentRuntimeFixture(Path(self.directory.name) / "ledger.db")
        self.identity = GraphIdentity("run-1", "thread-1", 1, "run-candidate.v1", 1)

    def tearDown(self):
        self.runtime.close()
        self.directory.cleanup()

    def initial(self):
        return {"identity": asdict(self.identity), "trigger_ref": "initial-snapshot", "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}

    def driver(self, saver):
        return DurableGraphAdapter(compile_run_graph(self.runtime, saver, max_tool_calls=4), saver, self.identity)

    async def drive(self, driver, position, limit=100):
        for _ in range(limit):
            if position.kind == "completion_candidate":
                return position
            state = (await driver.graph.aget_state(driver.config)).values
            if state.get("control_reason") == "LOOP_LIMIT_REACHED":
                return position
            position = await driver.advance(position)
        self.fail("Run graph did not converge")

    async def test_plan_react_evaluation_and_resumable_completion(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            complete = await self.drive(driver, await driver.start(self.initial()))
            self.assertEqual(complete.kind, "completion_candidate")
            self.assertEqual(complete.next_nodes, ("completion_gate",))
            self.assertEqual(self.runtime.model_requests, ["planner", "actor", "actor", "evaluator", "reporter"])
            self.assertEqual(self.runtime.executed, ["call-one", "call-two"])
            self.assertEqual(self.runtime.acceptances, 1)
            self.assertEqual(self.runtime.staged, 1)
            state = (await driver.graph.aget_state(driver.config)).values
            self.assertEqual(state["completion"], "completion-one")
            self.assertNotIn("status", state)
            loop, _ = await self.runtime.loop_snapshot(self.identity)
            self.assertEqual([event.kind for event in loop.events], ["actor_round", "observation", "actor_round"])
            continued = await driver.advance(complete, continuation_id="continuation-one")
            self.assertEqual(continued.next_nodes, ("input_sync",))
            await self.drive(driver, continued)
            self.assertEqual(self.runtime.executed, ["call-one", "call-two"])

    async def test_failed_machine_evidence_cannot_accept_or_finalize(self):
        self.runtime.valid_evidence = False
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            parked = await self.drive(driver, await driver.start(self.initial()))
            self.assertNotEqual(parked.kind, "completion_candidate")
            self.assertEqual(self.runtime.acceptances, 0)
            self.assertEqual(self.runtime.staged, 0)
            loop, _ = await self.runtime.loop_snapshot(self.identity)
            self.assertEqual(sum(event.kind == "actor_round" for event in loop.events), self.runtime.policy.max_step_rounds)

    async def test_input_batch_must_be_confirmed_before_any_model_request(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            initial = await driver.start(self.initial())
            self.assertEqual(initial.next_nodes, ("input_sync",))
            batch = InputBatch("batch-one", 1, 0, 1, 1, 0, 1, ("input-one",), hashlib.sha256(b'["input-one"]').hexdigest(), "inputs-one")
            written = await driver.apply_inputs(initial, batch)
            blocked = await driver.advance(written.position)
            self.assertEqual(blocked.next_nodes, ("input_sync",))
            self.assertEqual(self.runtime.model_requests, [])
            self.runtime.confirmed_cursor = {"applied_input_seq": 1, "context_revision": 1}
            complete = await self.drive(driver, blocked)
            self.assertEqual(complete.kind, "completion_candidate")

    async def test_production_root_reopens_initial_cursor_and_rejects_other_epoch(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            initial = await driver.start(self.initial())
            self.assertEqual(initial.next_nodes, ("input_sync",))
            await driver.stop_and_drain(timeout=1)
        async with open_checkpoint_store(self.path) as saver:
            wrong = DurableGraphAdapter(
                compile_run_graph(self.runtime, saver, max_tool_calls=4), saver,
                replace(self.identity, execution_epoch=2),
            )
            with self.assertRaises(GraphConflict):
                await wrong.inspect()
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), initial)
            completed = await self.drive(driver, initial)
            self.assertEqual(completed.kind, "completion_candidate")

    async def test_production_root_requires_original_trigger(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            initial = self.initial()
            del initial["trigger_ref"]
            with self.assertRaisesRegex(RunGraphError, "stable trigger"):
                await driver.start(initial)
            self.assertEqual(self.runtime.model_requests, [])

    async def test_cancelled_caller_drains_only_current_call_at_production_boundary(self):
        started, release = asyncio.Event(), asyncio.Event()
        execute = self.runtime.execute_tool_once

        async def blocked(identity, group, call):
            started.set()
            await release.wait()
            return await execute(identity, group, call)

        self.runtime.execute_tool_once = blocked
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            position = await driver.start(self.initial())
            for _ in range(40):
                if any(task.node == "execute_one_tool" for task in position.tasks):
                    break
                position = await driver.advance(position)
            self.assertTrue(any(task.node == "execute_one_tool" for task in position.tasks))
            advancing = asyncio.create_task(driver.advance(position))
            await asyncio.wait_for(started.wait(), timeout=5)
            advancing.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await advancing
            self.assertFalse((await driver.stop_and_drain(timeout=0)).writers_stopped)
            release.set()
            self.assertTrue((await driver.stop_and_drain(timeout=5)).writers_stopped)
            self.assertEqual(self.runtime.executed, ["call-one"])
            self.assertEqual((await driver.inspect()).kind, "boundary")


if __name__ == "__main__":
    unittest.main()
