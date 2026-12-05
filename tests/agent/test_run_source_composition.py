"""Complete RunGraph over authoritative role, source and semantic plan services.

Only the composition root, response contents and SDK HTTP transport are fixtures.
Source freshness, candidate binding, model adoption and plan acceptance use their
production services. This is a semantic-only run, not tool execution, bootstrap
activation, process-kill recovery or terminal Run/G3 acceptance.
"""

from dataclasses import asdict
from copy import deepcopy
import unittest

from devflow.agent.agent_documents import decode_agent_document, encode_agent_document
from devflow.agent.decisions import DecisionSource, PlanDocument, StepCandidate
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.run_graph import compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.inputs import InputService
from devflow.runtime.ports.agent import ModelRoleRequest
from tests.runtime import test_agent_sources as source_support


class SourceRunRuntime:
    def __init__(self, fixture):
        self.fixture = fixture
        self.inputs = InputService(fixture.scheduler, fixture.store)
        self.requests = []
        self.decisions = []
        self.steps = 1

    def __getattr__(self, name):
        if name in {"prepare_model_step", "request_model_once", "model_retry_ready"}:
            return getattr(self.fixture, name)
        return getattr(self.fixture.ledger, name)

    async def require_confirmed_inputs(self, identity, cursor, batch):
        return await self.inputs.require_confirmed_inputs(identity, cursor, batch)

    async def prepare_role_request(self, identity, role, trigger_ref, step_id):
        f = self.fixture
        f.assertEqual(identity, f.identity)
        await f.prepare_role(role, step_id)
        self.requests.append((role, trigger_ref, step_id, f.basis.sources.assembly_id))
        if role == "planner":
            f.payload = {"kind": "plan_proposal", "steps": [{
                "step_id": "explain", "ordinal": 1, "objective": "Explain the request",
                "goal_ids": ["explain"], "depends_on": [], "required": True,
                "acceptance": [asdict(f.criterion)], "constraints": [], "capabilities": [],
            }]}
            if self.steps == 2:
                second = deepcopy(f.payload["steps"][0])
                second.update(step_id="review", ordinal=2, objective="Review the explanation", depends_on=["explain"])
                f.payload["steps"].append(second)
        elif role == "actor":
            f.payload = {"kind": "step_candidate", "rationale": "Ready to evaluate", "evidence_ids": []}
        else:
            actors = [item for item in self.decisions if isinstance(item, StepCandidate)]
            if role == "evaluator":
                actor = next(item for item in reversed(actors) if item.source.basis.step_id == step_id)
                f.payload = {"kind": "accept_step", "rationale": "Semantics checked",
                    "criterion_ids": [f.criterion.criterion_id], "evidence_ids": [actor.candidate_ref]}
            elif role == "reporter":
                f.payload = {"kind": "final_report", "report": "Explanation complete",
                    "evidence_ids": [item.candidate_ref for item in actors]}
            else:
                raise AssertionError("Unexpected role in the semantic-only run")
        return ModelRoleRequest(f.prepared_step.request_id, role, trigger_ref)

    async def load_role_decision(self, identity, outcome):
        f = self.fixture
        decision = await f.roles.load_role_decision(identity, outcome)
        with f.db.snapshot() as connection:
            role = connection.execute("SELECT role FROM model_steps WHERE id=?", (outcome.model_step_id,)).fetchone()[0]
        f.ledger.register_decision(identity, decision, role=role)
        prior = next((item for item in self.decisions if item.source.model_step_id == outcome.model_step_id), None)
        if prior is None:
            self.decisions.append(decision)
        else:
            f.assertEqual(prior, decision)
        return decision

    async def current_decision_basis(self, identity, step):
        return await self.fixture.sources.current_decision_basis(identity, step)


class RunSourceCompositionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Reuse helpers by composition so unittest does not inherit A's cases.
        self.fixture = source_support.AgentSourceTests(
            "test_four_actual_roles_keep_original_plan_and_current_evidence",
        )
        f = self.fixture
        f.addCleanup, f.addAsyncCleanup, f.enterAsyncContext = self.addCleanup, self.addAsyncCleanup, self.enterAsyncContext
        f.setUp()
        async def checkpoint_check(identity, prepared):
            await f.driver.verify_prepared_step(identity, prepared)
        f.checkpoint_check = checkpoint_check
        self.runtime = SourceRunRuntime(f)
        self.segment_count = 0

    async def asyncSetUp(self):
        await self.fixture.asyncSetUp()

    def segment(self):
        self.segment_count += 1
        return "source_run_segment_" + str(self.segment_count)

    def driver(self, identity):
        f = self.fixture
        graph = compile_run_graph(self.runtime, f.saver, max_tool_calls=1)
        f.driver = DurableGraphAdapter(graph, f.saver, identity)
        self.addAsyncCleanup(f.stop_driver, f.driver)
        return f.driver

    async def exercise_run(self, *, steps):
        self.runtime.steps = steps
        f = self.fixture
        publication = f.sources.prepare_exposure(f.run["id"], model_profile=f.profile, role="planner", tools=())
        with f.db.transaction() as tx:
            exposure = f.sources.register_exposure(tx, f.identity, publication, server_now=f.now)
            tx.commit()
        control = f.sources.refresh_control_context(f.identity, "run_initial_control",
            dispatch=f.dispatch_spec(exposure, role="planner"))
        with f.db.snapshot() as connection:
            trigger = connection.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (f.run["id"],)).fetchone()[0]
            self.assertEqual(connection.execute("SELECT count(*) FROM model_steps").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
        self.assertFalse(f.http_calls)
        self.assertFalse(self.runtime.requests)
        initial = await f.ledger.plan_snapshot(f.identity)
        self.assertIsNone(initial.plan)
        self.assertEqual(initial.current_basis, control)

        async with open_checkpoint_store(f.root / "full_run_checkpoints.sqlite3") as saver:
            f.saver = saver
            coordinator = GraphCoordinator(f.scheduler, self.driver, inputs=self.runtime.inputs)
            position = await coordinator.start(f.identity, self.segment(), {
                "identity": asdict(f.identity), "trigger_ref": trigger,
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            })
            for _ in range(48):
                if position.kind == "completion_candidate":
                    break
                position = await coordinator.advance(position, self.segment())
            else:
                self.fail("Full semantic RunGraph did not reach its completion boundary")
            self.assertEqual(position.next_nodes, ("completion_gate",))
            values = (await f.driver.graph.aget_state(f.driver.config)).values
            self.assertEqual(values["route"], "completion")
            self.assertTrue(await coordinator.drain_cleanup())
            await f.driver.verify_completion_candidate(position, values["completion"])

        expected_roles = ["planner", *[role for _ in range(steps) for role in ("actor", "evaluator")], "reporter"]
        step_ids = ["explain"] if steps == 1 else ["explain", "review"]
        attempts = 2 * steps + 2
        self.assertEqual([item[0] for item in self.runtime.requests], expected_roles)
        self.assertEqual([item[2] for item in self.runtime.requests], [None, *[step for step in step_ids for _ in range(2)], None])
        self.assertEqual(len({item[3] for item in self.runtime.requests}), attempts)
        self.assertNotIn(control.sources.assembly_id, {item[3] for item in self.runtime.requests})
        self.assertEqual(len(f.http_calls), attempts)
        f.read_file.assert_not_called()
        with f.db.snapshot() as connection:
            plan_row = connection.execute("SELECT * FROM agent_plans WHERE run_id=?", (f.run["id"],)).fetchone()
            plan = decode_agent_document(plan_row["document"].encode(), expected_type=PlanDocument)
            sources = [decode_agent_document(row[0].encode(), expected_type=DecisionSource) for row in connection.execute(
                "SELECT source FROM role_candidates ORDER BY rowid")]
            self.assertEqual(plan.basis, sources[0].basis)
            self.assertEqual(plan.basis.sources.assembly_id, self.runtime.requests[0][3])
            self.assertEqual([source.basis.sources.assembly_id for source in sources], [item[3] for item in self.runtime.requests])
            self.assertNotEqual(sources[1].basis.evidence_digest, sources[2].basis.evidence_digest)
            self.assertEqual(connection.execute("SELECT status FROM runs WHERE id=?", (f.run["id"],)).fetchone()[0], "running")
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (f.run["id"],)).fetchone()[0], 1)
            for table, expected in (("model_attempts", attempts), ("role_candidates", attempts), ("agent_decisions", attempts),
                    ("agent_context_bindings", attempts + 1), ("agent_plans", 1), ("agent_step_acceptances", steps),
                    ("agent_completion_candidates", 1), ("agent_loop_events", steps), ("tool_calls", 0),
                    ("agent_plan_invalidations", 0), ("agent_acceptance_invalidations", 0)):
                self.assertEqual(connection.execute("SELECT count(*) FROM " + table).fetchone()[0], expected, table)
            completion = connection.execute("SELECT id FROM agent_completion_candidates").fetchone()[0]
            self.assertEqual(values["completion"], completion)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments WHERE status!='settled'").fetchone()[0], 0)
        snapshot = await f.ledger.plan_snapshot(f.identity)
        self.assertEqual(encode_agent_document(snapshot.plan), encode_agent_document(plan))
        self.assertEqual(snapshot.current_basis, plan.basis)
        self.assertEqual(snapshot.accepted_step_ids, frozenset(step_ids))
        self.assertTrue(await f.ledger.completion_ready(f.identity))

    async def test_full_four_role_run_preserves_plan_and_stages_completion(self):
        await self.exercise_run(steps=1)

    async def test_later_step_evidence_preserves_prior_acceptance_and_dependency_order(self):
        await self.exercise_run(steps=2)


if __name__ == "__main__":
    unittest.main()
