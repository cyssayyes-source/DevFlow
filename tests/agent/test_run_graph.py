from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import AsyncMock, patch

from devflow.agent.decisions import (
    AcceptanceCriterion, AcceptStep, ContinueStep, DecisionSource, FinalReport, LoopEvent,
    LoopPolicy, LoopState, PlanDocument, PlanPointer, PlanProposal,
    PlanRequirements, PlanStep, QuestionProposal, ReplanDecision, ReplanRequest,
    StepCandidate, ToolDecision, record_loop_event,
)
from devflow.agent.agent_documents import decode_agent_document, encode_agent_document
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.human import WaitRequest
from devflow.agent.model_call import ModelOutcome, ModelRoleRequest, PreparedModelStep
from devflow.agent.role_output import question_comparison_digest
from devflow.agent.run_graph import (
    AcceptanceEvidence, ObservationProgress, PlanSnapshot, RunGraphError,
    compile_run_graph, select_ready_step,
)
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition, InputBatch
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
        self.plan = replace(self.plan, basis=self.current_basis())
        self.staged = 0
        self.actor_decision = None
        self.question_prompt = "Choose a target"

    async def require_confirmed_inputs(self, identity, cursor, batch):
        return "ready" if cursor == self.confirmed_cursor else "pending"

    def current_basis(self):
        value = basis()
        encoded = json.dumps([asdict(item) for item in value.sources.sources], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return replace(value, sources=replace(value.sources, source_validity_digest=hashlib.sha256(encoded).hexdigest()), **self.confirmed_cursor)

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
            if self.actor_decision == "question":
                decision = QuestionProposal(source, "question-one", "proposal-question")
            elif self.actor_decision == "replan":
                decision = ReplanRequest(source, "replan-reason")
        elif step.role == "evaluator":
            decision = AcceptStep(source, "acceptance-one")
        else:
            decision = FinalReport(source, "report-one")
        self.decisions[outcome.response_ref] = decision
        self.put("decision:" + outcome.response_ref, json.loads(encode_agent_document(decision, role=step.role)))
        self.put("model:" + step.model_step_id, asdict(outcome))
        return outcome

    async def model_retry_ready(self, identity, step, outcome):
        raise AssertionError("No retry expected")

    async def load_role_decision(self, identity, outcome):
        if outcome.response_ref in self.decisions:
            return self.decisions[outcome.response_ref]
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", ("decision:" + outcome.response_ref,)).fetchone()
        return decode_agent_document(row[0].encode("utf-8"))

    async def load_plan_proposal(self, identity, decision):
        self.plan = replace(self.plan, basis=self.current_basis())
        return self.plan

    async def accept_plan(self, identity, decision, plan):
        self.put("plan", asdict(plan.pointer))
        return "accepted-plan-one"

    async def prepare_question(self, identity, decision):
        if self.actor_decision != "question":
            raise AssertionError("No question expected")
        self.put("question:" + decision.source.response_ref, decision.question_key)
        return WaitRequest("question-request", "question", decision.proposal_ref, 0, 0)

    async def question_comparison_digest(self, identity, decision):
        source = decision.source.basis
        return question_comparison_digest({"context": {
            "run_id": identity.run_id, "workspace_id": "fixture-workspace",
            "execution_epoch": identity.execution_epoch, "based_input_seq": source.applied_input_seq,
            "context_revision": source.context_revision}, "question_key": decision.question_key,
            "prompt": self.question_prompt, "allow_skip": True, "response_schema": {
                "type": "object", "additionalProperties": False, "required": ["target"], "properties": {
                    "target": {"type": "string", "title": "Target", "minLength": 1, "maxLength": 40}}}})

    async def acceptance_evidence(self, identity, decision):
        return (AcceptanceEvidence("regression", "machine", "passed" if self.valid_evidence else "failed", True, "evidence-test"),)

    async def accept_step(self, identity, decision):
        self.acceptances += 1
        self.put("accepted-step", "step-one")
        return "accepted-step-one"

    async def record_replan(self, identity, decision):
        if self.actor_decision != "replan":
            raise AssertionError("No replan expected")
        self.put("replan:" + decision.source.response_ref, decision.reason_ref)
        return decision.reason_ref

    async def committed_replan(self, identity, step, decision):
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", ("replan:" + decision.source.response_ref,)).fetchone()
        return json.loads(row[0]) if row else None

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


async def _count_prefix_worker(root, encoded_position, decision_kind):
    origin = decode_graph_document(encoded_position, expected_type=GraphPosition)
    runtime = AgentRuntimeFixture(root / "ledger.db")
    runtime.actor_decision = decision_kind
    runtime.policy = replace(runtime.policy, max_events=2)
    persist = runtime.persist_loop_update

    async def persisted_barrier(identity, previous, update):
        await persist(identity, previous, update)
        if len(update.state.events) == 1:
            print(json.dumps({"phase": "first_count_saved"}), flush=True)
            await asyncio.Event().wait()

    runtime.persist_loop_update = persisted_barrier
    try:
        async with open_checkpoint_store(root / "graph.db") as saver:
            driver = DurableGraphAdapter(compile_run_graph(runtime, saver, max_tool_calls=4), saver, origin.identity)
            await driver.advance(origin)
    finally:
        runtime.close()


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

    async def test_entry_tools_return_to_planner_then_can_answer_without_plan(self):
        runtime = self.runtime
        async def entry(identity, step):
            runtime.model_requests.append(step.role)
            outcome = ModelOutcome(step.model_step_id, "accepted", "attempt-" + step.model_step_id, "response-" + step.model_step_id)
            source = DecisionSource(await runtime.current_decision_basis(identity, step), step.model_step_id,
                                    outcome.attempt_id, outcome.response_ref)
            complete = runtime.db.execute("SELECT 1 FROM receipts WHERE key='call-two'").fetchone()
            decision = FinalReport(source, "entry-answer") if complete else ToolDecision(source, "group-one")
            runtime.decisions[outcome.response_ref] = decision
            runtime.put("decision:" + outcome.response_ref, json.loads(encode_agent_document(decision, role="planner")))
            return outcome

        runtime.request_model_once = entry
        runtime.completion_ready = AsyncMock(return_value=True)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            complete = await self.drive(driver, await driver.start(self.initial()))
            self.assertEqual(complete.kind, "completion_candidate")
            self.assertEqual(runtime.model_requests, ["planner", "planner"])
            self.assertEqual(runtime.executed, ["call-one", "call-two"])
            self.assertIsNone(runtime.db.execute("SELECT 1 FROM receipts WHERE key='plan'").fetchone())
            loop, _ = await runtime.loop_snapshot(self.identity)
            self.assertEqual([(event.kind, event.step_id) for event in loop.events], [("observation", "run")])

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

    def distinct_role_assemblies(self):
        original = self.runtime.current_decision_basis

        async def current(identity, step):
            value = await original(identity, step)
            if step.role == "planner":
                return value
            return replace(value, sources=replace(value.sources, assembly_id="assembly-" + step.model_step_id))

        self.runtime.current_decision_basis = current

    async def test_original_plan_survives_distinct_role_assemblies_and_reopen(self):
        self.distinct_role_assemblies()
        original_plan = encode_agent_document(self.runtime.plan)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            position = await driver.start(self.initial())
            for _ in range(100):
                if self.runtime.acceptances:
                    break
                position = await driver.advance(position)
            else:
                self.fail("Evaluation did not accept the step")
            self.assertEqual(self.runtime.model_requests, ["planner", "actor", "actor", "evaluator"])
            self.assertEqual(encode_agent_document(self.runtime.plan), original_plan)
            decisions = tuple(self.runtime.decisions.values())
            assemblies = {item.source.basis.sources.assembly_id for item in decisions}
            self.assertEqual(len(assemblies), len(decisions))
            self.assertEqual(len(decisions), 4)
            saved_loop, _ = await self.runtime.loop_snapshot(self.identity)
            self.assertTrue((await driver.stop_and_drain(timeout=1)).writers_stopped)
        self.runtime.close()
        self.runtime = AgentRuntimeFixture(Path(self.directory.name) / "ledger.db")
        self.distinct_role_assemblies()
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            snapshot = await self.runtime.plan_snapshot(self.identity)
            self.assertEqual(snapshot.plan.basis, snapshot.current_basis)
            self.assertEqual(encode_agent_document(snapshot.plan), original_plan)
            self.assertIsNone(select_ready_step(snapshot))
            complete = await self.drive(driver, position)
            self.assertEqual(complete.kind, "completion_candidate")
            self.assertEqual(self.runtime.model_requests, ["reporter"])
            report = next(iter(self.runtime.decisions.values()))
            self.assertNotEqual(report.source.basis.sources.assembly_id, snapshot.plan.basis.sources.assembly_id)
            self.assertEqual(encode_agent_document(self.runtime.plan), original_plan)
            self.assertEqual((await self.runtime.loop_snapshot(self.identity))[0], saved_loop)

    async def test_original_plan_source_recheck_failure_stops_new_role(self):
        self.distinct_role_assemblies()
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            position = await driver.start(self.initial())
            for _ in range(30):
                if self.runtime.db.execute("SELECT 1 FROM receipts WHERE key='plan'").fetchone():
                    break
                position = await driver.advance(position)
            else:
                self.fail("Plan was not accepted")
            original = await self.runtime.plan_snapshot(self.identity)
            self.assertEqual(original.plan.basis, original.current_basis)
            await driver.stop_and_drain(timeout=1)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            with patch.object(self.runtime, "plan_snapshot", new=AsyncMock(
                side_effect=RunGraphError("Original plan source revoked"),
            )), patch.object(self.runtime, "prepare_role_request", new=AsyncMock(
                side_effect=AssertionError("Role prepared after failed plan source recheck"),
            )):
                with self.assertRaisesRegex(RunGraphError, "Original plan source revoked"):
                    for _ in range(4):
                        position = await driver.advance(position)
            self.assertEqual(self.runtime.model_requests, ["planner"])
            self.assertEqual((await self.runtime.loop_snapshot(self.identity))[0].events, ())
            self.assertEqual(self.runtime.staged, 0)

    async def test_limit_survives_driver_and_runtime_restart_before_another_model_request(self):
        await self.assert_limit_survives_restart(max_step_rounds=1)

    async def test_question_batch_refusal_survives_restart_without_another_model_request(self):
        await self.assert_limit_survives_restart(actor_decision="question", max_events=1)

    async def test_replan_batch_refusal_survives_restart_without_another_model_request(self):
        await self.assert_limit_survives_restart(actor_decision="replan", max_events=1)

    async def assert_limit_survives_restart(self, *, actor_decision=None, **policy):
        self.runtime.actor_decision = actor_decision
        self.runtime.policy = replace(self.runtime.policy, **policy)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            parked = await self.drive(driver, await driver.start(self.initial()))
            self.assertEqual(self.runtime.model_requests, ["planner", "actor"])
            original_loop, _ = await self.runtime.loop_snapshot(self.identity)
            await driver.stop_and_drain(timeout=1)
        self.runtime.close()
        self.runtime = AgentRuntimeFixture(Path(self.directory.name) / "ledger.db")
        self.runtime.actor_decision = actor_decision
        self.runtime.policy = replace(self.runtime.policy, **policy)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), parked)
            with patch.object(self.runtime, "request_model_once", new=AsyncMock(side_effect=AssertionError("Model called after limit"))), patch.object(
                self.runtime, "prepare_role_request", new=AsyncMock(side_effect=AssertionError("Role prepared after limit")),
            ):
                for _ in range(12):
                    parked = await driver.advance(parked)
            self.assertEqual((await self.runtime.loop_snapshot(self.identity))[0], original_loop)
            self.assertEqual(self.runtime.model_requests, [])

    def dispatch_state(self, decision, role, *, selected_step="step-one"):
        source = decision.source
        self.runtime.decisions[source.response_ref] = decision

        async def current(*args):
            return source.basis

        self.runtime.current_decision_basis = current
        return {"identity": asdict(self.identity), "role": role, "step_id": selected_step,
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
                "model_step": asdict(PreparedModelStep("request", source.model_step_id, role, "input", "a" * 64)),
                "model_outcome": asdict(ModelOutcome(source.model_step_id, "accepted", source.attempt_id, source.response_ref))}

    def decision_source(self, *, step_id="step-one"):
        return DecisionSource(replace(basis(), plan=self.runtime.plan.pointer, step_id=step_id), "model-one", "attempt-one", "response-one")

    async def test_multicounter_refusal_records_dispatched_actor_and_returns_control_without_effect(self):
        self.runtime.policy = replace(self.runtime.policy, max_events=1)
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_run_graph(self.runtime, saver, max_tool_calls=4)
            for decision in (QuestionProposal(self.decision_source(), "key", "proposal"), ReplanRequest(self.decision_source(), "reason")):
                with self.subTest(decision=decision.kind):
                    state = self.dispatch_state(decision, "actor")
                    result = await graph.builder.nodes["dispatch_decision"].runnable.ainvoke(state)
                    self.assertEqual(result["route"], "control")
                    self.assertEqual(result["control_reason"], "LOOP_LIMIT_REACHED")
                    loop, _ = await self.runtime.loop_snapshot(self.identity)
                    self.assertEqual([event.kind for event in loop.events], ["actor_round"])
                    self.assertEqual(loop.events[0].event_id, "model-one:actor")

    async def test_evaluator_decisions_reject_wrong_step_before_count_or_effect(self):
        source = self.decision_source(step_id="step-other")
        decisions = (AcceptStep(source, "acceptance"), ContinueStep(source, "gaps"),
                     ReplanDecision(source, "reason"), QuestionProposal(source, "question-key", "proposal"))
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_run_graph(self.runtime, saver, max_tool_calls=4)
            for decision in decisions:
                with self.subTest(decision=decision.kind):
                    with self.assertRaisesRegex(RunGraphError, "plan step"):
                        await graph.builder.nodes["dispatch_decision"].runnable.ainvoke(self.dispatch_state(decision, "evaluator"))
                    self.assertEqual((await self.runtime.loop_snapshot(self.identity))[0].events, ())
                    self.assertEqual(self.runtime.acceptances, 0)

    async def test_committed_replan_replays_exhausted_limits_without_new_effect(self):
        self.runtime.actor_decision = "replan"
        self.runtime.policy = replace(self.runtime.policy, max_replans=1)
        decision = ReplanRequest(self.decision_source(), "reason")
        state = self.dispatch_state(decision, "actor")
        async with open_checkpoint_store(self.path) as saver:
            dispatch = compile_run_graph(self.runtime, saver, max_tool_calls=4).builder.nodes["dispatch_decision"].runnable
            first = await dispatch.ainvoke(state)
            self.assertEqual((first["route"], first["control_reason"]), ("control", "LOOP_LIMIT_REACHED"))
            self.assertIn("replans", first["loop_limits"])
            loop = (await self.runtime.loop_snapshot(self.identity))[0]
            with patch.object(self.runtime, "current_decision_basis", new=AsyncMock(side_effect=AssertionError("Fresh basis for committed receipt"))), \
                    patch.object(self.runtime, "record_replan", new=AsyncMock(side_effect=AssertionError("Recommitted replan"))):
                self.assertEqual(await dispatch.ainvoke(state), first)
            self.assertEqual((await self.runtime.loop_snapshot(self.identity))[0], loop)

    async def test_committed_replan_rejects_changed_receipt_and_graph_binding(self):
        decision = ReplanRequest(self.decision_source(), "reason")
        async with open_checkpoint_store(self.path) as saver:
            dispatch = compile_run_graph(self.runtime, saver, max_tool_calls=4).builder.nodes["dispatch_decision"].runnable
            state = self.dispatch_state(decision, "actor")
            with patch.object(self.runtime, "committed_replan", new=AsyncMock(return_value="another-reason")):
                with self.assertRaisesRegex(RunGraphError, "original reason"):
                    await dispatch.ainvoke(state)
            with patch.object(self.runtime, "committed_replan", new=AsyncMock(return_value=decision.reason_ref)):
                changed_step = {**state, "step_id": "another-step"}
                changed_outcome = {**state, "model_outcome": {**state["model_outcome"], "attempt_id": "another-attempt"}}
                for changed in (changed_step, changed_outcome):
                    with self.subTest(changed=changed), self.assertRaises(RunGraphError):
                        await dispatch.ainvoke(changed)
            self.assertEqual((await self.runtime.loop_snapshot(self.identity))[0].events, ())

    async def test_question_content_comparison_counts_distinct_keys_and_blocks_next_request(self):
        self.runtime.actor_decision = "question"
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_run_graph(self.runtime, saver, max_tool_calls=4)
            dispatch = graph.builder.nodes["dispatch_decision"].runnable
            decisions = []
            for number in range(2):
                source = replace(self.decision_source(), model_step_id="model-" + str(number),
                    attempt_id="attempt-" + str(number), response_ref="response-" + str(number))
                decision = QuestionProposal(source, "assigned-key-" + str(number), "proposal-" + str(number))
                state = self.dispatch_state(decision, "actor")
                result = await dispatch.ainvoke(state)
                self.assertEqual(result["route"], "human")
                decisions.append(decision)
            self.assertIn("repeated_questions", result["loop_limits"])
            loop, _ = await self.runtime.loop_snapshot(self.identity)
            questions = [event for event in loop.events if event.kind == "question"]
            self.assertEqual([event.event_id for event in questions], ["model-0:question", "model-1:question"])
            self.assertEqual(questions[0].action_digest, questions[1].action_digest)
            self.assertNotEqual(questions[0].action_digest, hashlib.sha256(decisions[0].question_key.encode()).hexdigest())
            await dispatch.ainvoke(state)
            self.assertEqual((await self.runtime.loop_snapshot(self.identity))[0], loop)
            with patch.object(self.runtime, "prepare_role_request", new=AsyncMock(side_effect=AssertionError("New request after question limit"))):
                blocked = await graph.builder.nodes["prepare_role"].runnable.ainvoke({**state, "trigger_ref": "answered"})
            self.assertEqual(blocked["route"], "control")
            self.assertIn("repeated_questions", blocked["loop_limits"])

    async def test_changed_question_content_keeps_next_request_eligible(self):
        self.runtime.actor_decision = "question"
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_run_graph(self.runtime, saver, max_tool_calls=4)
            for number, prompt in enumerate(("Choose a target", "Choose another target")):
                self.runtime.question_prompt = prompt
                source = replace(self.decision_source(), model_step_id="model-" + str(number),
                    attempt_id="attempt-" + str(number), response_ref="response-" + str(number))
                state = self.dispatch_state(QuestionProposal(source, "key-" + str(number), "proposal-" + str(number)), "actor")
                result = await graph.builder.nodes["dispatch_decision"].runnable.ainvoke(state)
                self.assertNotIn("repeated_questions", result["loop_limits"])
            prepared = await graph.builder.nodes["prepare_role"].runnable.ainvoke({**state, "trigger_ref": "answered"})
            self.assertEqual(prepared["route"], "model")

    async def test_invalid_question_comparison_refuses_before_counter_or_wait(self):
        decision = QuestionProposal(self.decision_source(), "assigned-key", "proposal")
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_run_graph(self.runtime, saver, max_tool_calls=4)
            for comparison in (None, "", "a" * 63, "A" * 64, "g" * 64, 123):
                with self.subTest(comparison=comparison), patch.object(
                    self.runtime, "question_comparison_digest", new=AsyncMock(return_value=comparison)
                ), patch.object(self.runtime, "prepare_question", new=AsyncMock(side_effect=AssertionError("Wait prepared"))):
                    with self.assertRaisesRegex(RunGraphError, "canonical content digest"):
                        await graph.builder.nodes["dispatch_decision"].runnable.ainvoke(self.dispatch_state(decision, "actor"))
                    self.assertEqual((await self.runtime.loop_snapshot(self.identity))[0].events, ())

    async def test_previous_step_no_progress_does_not_block_new_step_decision(self):
        previous, policy = await self.runtime.loop_snapshot(self.identity)
        for number in range(3):
            update = record_loop_event(previous, LoopEvent(str(number), "observation", "step-one", "a", "b", "c"), policy)
            await self.runtime.persist_loop_update(self.identity, previous, update)
            previous = update.state
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_run_graph(self.runtime, saver, max_tool_calls=4)
            state = self.dispatch_state(ToolDecision(self.decision_source(step_id="step-two"), "group-two"), "actor", selected_step="step-two")
            state["trigger_ref"] = "new-step"
            prepared = await graph.builder.nodes["prepare_role"].runnable.ainvoke(state)
            self.assertEqual(prepared["route"], "model")
            result = await graph.builder.nodes["dispatch_decision"].runnable.ainvoke(state)
            self.assertEqual(result["route"], "tools")
            self.assertNotIn("no_progress", result["loop_limits"])

    async def test_no_progress_allows_evaluator_but_blocks_new_actor_request(self):
        previous, policy = await self.runtime.loop_snapshot(self.identity)
        for number in range(3):
            update = record_loop_event(previous, LoopEvent(str(number), "observation", "step-one", "a", "b", "c"), policy)
            await self.runtime.persist_loop_update(self.identity, previous, update)
            previous = update.state
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_run_graph(self.runtime, saver, max_tool_calls=4)
            state = {**self.initial(), "step_id": "step-one", "role": "actor"}
            actor = await graph.builder.nodes["prepare_role"].runnable.ainvoke(state)
            self.assertEqual(actor["route"], "control")
            evaluation = await graph.builder.nodes["prepare_role"].runnable.ainvoke({**state, "role": "evaluator"})
            self.assertEqual(evaluation["route"], "model")

    async def test_process_loss_between_actor_and_question_counters_replays_only_missing_count(self):
        await self.assert_counter_prefix_recovered("question")

    async def test_process_loss_between_actor_and_replan_counters_replays_only_missing_count(self):
        await self.assert_counter_prefix_recovered("replan")

    async def assert_counter_prefix_recovered(self, decision_kind):
        self.runtime.actor_decision = decision_kind
        self.runtime.policy = replace(self.runtime.policy, max_events=2)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            position = await driver.start(self.initial())
            for _ in range(30):
                state = (await driver.graph.aget_state(driver.config)).values
                if position.next_nodes == ("dispatch_decision",) and state.get("role") == "actor":
                    break
                position = await driver.advance(position)
            else:
                self.fail("Actor dispatch boundary was not reached")
            self.assertEqual(self.runtime.model_requests, ["planner", "actor"])
            await driver.stop_and_drain(timeout=1)
        self.runtime.close()
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "tests.agent.test_run_graph", "--count-prefix-worker", self.directory.name,
            encode_graph_document(position).decode("utf-8"), decision_kind,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            line = await asyncio.wait_for(process.stdout.readline(), 20)
            if not line:
                _, errors = await asyncio.wait_for(process.communicate(), 5)
                self.fail("Count worker exited before its commit: " + errors.decode("utf-8", errors="replace"))
            self.assertEqual(json.loads(line), {"phase": "first_count_saved"})
        finally:
            if process.returncode is None:
                process.kill()
            await asyncio.wait_for(process.communicate(), 10)
            self.runtime = AgentRuntimeFixture(Path(self.directory.name) / "ledger.db")
            self.runtime.actor_decision = decision_kind
            self.runtime.policy = replace(self.runtime.policy, max_events=2)
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual([event.kind for event in (await self.runtime.loop_snapshot(self.identity))[0].events], ["actor_round"])
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            resumed = await driver.advance(position)
            self.assertEqual(resumed.next_nodes, ("human",) if decision_kind == "question" else ("control_boundary",))
            self.assertEqual(self.runtime.model_requests, [])
            loop, _ = await self.runtime.loop_snapshot(self.identity)
            self.assertEqual([event.kind for event in loop.events], ["actor_round", decision_kind])
            self.assertEqual(len({event.event_id for event in loop.events}), 2)
            self.assertEqual(self.runtime.db.execute("SELECT count(*) FROM receipts WHERE key LIKE ?", (decision_kind + ":%",)).fetchone()[0], 1)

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
    if len(sys.argv) == 5 and sys.argv[1] == "--count-prefix-worker":
        asyncio.run(_count_prefix_worker(Path(sys.argv[2]), sys.argv[3].encode("utf-8"), sys.argv[4]))
    else:
        unittest.main()
