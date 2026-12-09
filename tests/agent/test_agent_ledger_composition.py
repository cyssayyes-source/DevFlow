"""RunGraph decision nodes over actual adoption, plan and loop ledgers.

The Provider, source acquisition and candidate verifier are explicit fixtures
from the runtime tests. Planner cases kill a child after actual plan commit and
reopen the real graph checkpoint. Same-epoch fixture ownership does not prove
production role registration, generic tool mapping or A6 recovery admission.
"""

import asyncio
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest

from devflow.agent.agent_documents import decode_agent_document, encode_agent_document
from devflow.agent.decisions import PlanPointer
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.run_graph import compile_run_graph, select_ready_step
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.agent_ledger import AgentLedger
from devflow.runtime.health import HealthGate
from devflow.runtime.ports.agent import ModelOutcome, ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.graph import GraphPosition
from devflow.runtime.scheduler import RunScheduler
from tests.runtime import test_agent_ledger as ledger_support


class LedgerDispatchRuntime:
    def __init__(self, fixture):
        self.fixture = fixture

    def __getattr__(self, name):
        return getattr(self.fixture.ledger, name)

    async def load_role_decision(self, identity, outcome):
        with self.fixture.db.snapshot() as connection:
            row = connection.execute(
                "SELECT document FROM agent_decisions WHERE run_id=? AND model_step_id=?",
                (identity.run_id, outcome.model_step_id),
            ).fetchone()
        return decode_agent_document(row[0].encode())

    async def current_decision_basis(self, identity, step):
        return self.fixture.current


class PlannerCommitRuntime(LedgerDispatchRuntime):
    """Fixture role selection; the real Gateway only reuses its adopted attempt."""

    def __init__(self, fixture, state, *, lose_reply=False, refresh_head=False):
        super().__init__(fixture)
        self.state, self.lose_reply, self.refresh_head = state, lose_reply, refresh_head

    async def require_confirmed_inputs(self, identity, cursor, batch):
        if identity != self.fixture.identity or cursor != {"applied_input_seq": 0, "context_revision": 0} or batch is not None:
            raise AssertionError("Unexpected fixture input boundary")
        return "ready"

    async def prepare_role_request(self, identity, role, trigger_ref, step_id):
        if role != "planner" or step_id is not None:
            raise AssertionError("No second role may start in the planner commit window")
        return ModelRoleRequest(self.state["model_step"]["request_id"], role, trigger_ref)

    async def prepare_model_step(self, identity, request):
        return PreparedModelStep(**self.state["model_step"])

    async def request_model_once(self, identity, step):
        return await self.fixture.model.gateway.request_once(identity, step)

    async def current_decision_basis(self, identity, step):
        current = self.fixture.current
        if self.refresh_head:
            with self.fixture.db.snapshot() as connection:
                head = connection.execute("SELECT plan_id,plan_version FROM agent_plan_heads WHERE run_id=?", (identity.run_id,)).fetchone()
            if head[0] is not None:
                current = replace(current, plan=PlanPointer(*head))
        return current

    async def accept_plan(self, identity, decision, plan):
        receipt = await self.fixture.ledger.accept_plan(identity, decision, plan)
        if self.lose_reply:
            print(json.dumps({"phase": "plan_committed"}), flush=True)
            await asyncio.Event().wait()
        return receipt


async def plan_commit_worker(root, encoded_position):
    position = decode_graph_document(encoded_position, expected_type=GraphPosition)
    identity = position.identity
    with DataDirectoryLease(root) as lease:
        database = SqliteDatabase(root / "business.sqlite3")
        database.initialize()
        store = LocalArtifactStore(root / "artifacts", SqliteArtifactRegistry(database))
        health = HealthGate()
        health.finish_reconcile(0)
        scheduler = RunScheduler(database, health, lease, worker_id="worker")
        with database.snapshot() as connection:
            row = connection.execute("SELECT document FROM agent_decisions WHERE run_id=?", (identity.run_id,)).fetchone()
        decision = decode_agent_document(row[0].encode())

        def current(tx, requested_identity):
            if requested_identity != identity:
                raise AssertionError("Worker changed its original identity")
            return decision.source.basis

        def sources(tx, basis, now):
            if basis != decision.source.basis:
                raise AssertionError("Worker changed its fixture source")

        def candidate(tx, requested_identity, proposed):
            if requested_identity != identity or proposed != decision:
                raise AssertionError("Worker changed its registered decision")

        ledger = AgentLedger(scheduler, store, current_basis=current, source_check=sources, decision_check=candidate)
        fixture = SimpleNamespace(db=database, identity=identity, current=decision.source.basis, ledger=ledger)
        runtime = PlannerCommitRuntime(fixture, {}, lose_reply=True)
        async with open_checkpoint_store(root / "decision-checkpoints.sqlite3") as saver:
            driver = DurableGraphAdapter(compile_run_graph(runtime, saver, max_tool_calls=4), saver, identity)
            await driver.advance(position)


class AgentLedgerGraphChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture = ledger_support.AgentLedgerTests(
            "test_semantic_plan_acceptance_restart_and_candidate_never_terminalize",
        )
        self.fixture.addCleanup = self.addCleanup
        self.fixture.setUp()
        self.runtime = LedgerDispatchRuntime(self.fixture)
        self.identity = self.fixture.identity
        self.path = self.fixture.model.root / "decision-checkpoints.sqlite3"

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def state(self, decision):
        with self.fixture.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM model_steps WHERE id=?", (decision.source.model_step_id,)).fetchone()
        step = PreparedModelStep(row["request_id"], row["id"], row["role"], row["input_artifact_id"], row["input_hash"])
        outcome = ModelOutcome(row["id"], "accepted", row["accepted_attempt_id"], row["response_ref"])
        return {
            "identity": asdict(self.identity), "role": step.role,
            "step_id": decision.source.basis.step_id,
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            "model_step": asdict(step), "model_outcome": asdict(outcome),
        }

    def role_basis(self, assembly, *, step="inspect", evidence="c" * 64):
        self.fixture.current = replace(
            self.fixture.current, step_id=step, evidence_digest=evidence,
            sources=replace(self.fixture.current.sources, assembly_id=assembly),
        )

    async def dispatch(self, saver, decision):
        graph = compile_run_graph(self.runtime, saver, max_tool_calls=4)
        return await graph.builder.nodes["dispatch_decision"].runnable.ainvoke(self.state(decision))

    def table_count(self, table):
        # Table names are fixed test literals, never model or user input.
        with self.fixture.db.snapshot() as connection:
            return connection.execute("SELECT count(*) FROM " + table).fetchone()[0]

    async def test_actual_plan_actor_evaluator_reporter_keep_original_basis(self):
        _, plan = await self.fixture.plan()
        original = encode_agent_document(plan)
        self.role_basis("actor-assembly")
        actor = await self.fixture.adopt("actor", {
            "kind": "step_candidate", "rationale": "Ready for independent evaluation.", "evidence_ids": [],
        })
        async with open_checkpoint_store(self.path) as saver:
            result = await self.dispatch(saver, actor)
            self.assertEqual((result["route"], result["role"]), ("role", "evaluator"))
            snapshot = await self.fixture.ledger.plan_snapshot(self.identity)
            self.assertEqual(encode_agent_document(snapshot.plan), original)
            self.assertEqual(snapshot.current_basis, plan.basis)
            self.assertEqual(select_ready_step(snapshot), "inspect")
            self.role_basis("evaluator-assembly")
            acceptance = await self.fixture.acceptance()
            result = await self.dispatch(saver, acceptance)
            self.assertEqual(result["route"], "input_sync")
            receipt = result["trigger_ref"]
        self.fixture.ledger = self.fixture.restart()
        self.runtime = LedgerDispatchRuntime(self.fixture)
        async with open_checkpoint_store(self.path) as saver:
            replay = await self.dispatch(saver, acceptance)
            self.assertEqual(replay["trigger_ref"], receipt)
            self.assertEqual(self.table_count("agent_step_acceptances"), 1)
            self.role_basis("reporter-assembly", step=None)
            snapshot = await self.fixture.ledger.plan_snapshot(self.identity)
            self.assertEqual(encode_agent_document(snapshot.plan), original)
            self.assertEqual(snapshot.current_basis, plan.basis)
            self.assertIsNone(select_ready_step(snapshot))
            report = await self.fixture.adopt("reporter", {
                "kind": "final_report", "report": "Requested inspection completed.", "evidence_ids": [],
            })
            completed = await self.dispatch(saver, report)
            self.assertEqual(completed["route"], "completion")
            self.assertEqual((await self.dispatch(saver, report))["completion"], completed["completion"])
        self.assertEqual(self.table_count("agent_completion_candidates"), 1)
        self.assertEqual(self.table_count("agent_loop_events"), 1)
        self.assertEqual(self.table_count("agent_acceptance_invalidations"), 0)
        self.assertEqual(self.table_count("model_attempts"), 4)
        with self.fixture.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM runs WHERE id=?", (self.identity.run_id,)).fetchone()[0], "running")
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?", (self.identity.run_id,)).fetchone()[0], 1)

    async def test_committed_actor_count_replays_before_original_replan(self):
        await self.fixture.plan()
        self.role_basis("actor-replan-assembly")
        decision = await self.fixture.adopt("actor", {
            "kind": "replan_request", "rationale": "The requested order changed.", "evidence_ids": [],
        })
        original = self.fixture.ledger.persist_loop_update

        async def lose_reply(identity, previous, update):
            await original(identity, previous, update)
            raise RuntimeError("Injected loss after committed count")

        self.fixture.ledger.persist_loop_update = lose_reply
        async with open_checkpoint_store(self.path) as saver:
            with self.assertRaisesRegex(RuntimeError, "Injected loss"):
                await self.dispatch(saver, decision)
        self.assertEqual(self.table_count("agent_loop_events"), 1)
        self.assertEqual(self.table_count("agent_replans"), 0)
        self.fixture.ledger = self.fixture.restart()
        self.runtime = LedgerDispatchRuntime(self.fixture)
        async with open_checkpoint_store(self.path) as saver:
            result = await self.dispatch(saver, decision)
            self.assertEqual(result["route"], "input_sync")
            self.assertEqual(result["trigger_ref"], decision.reason_ref)
        loop, _ = await self.fixture.ledger.loop_snapshot(self.identity)
        self.assertEqual([event.kind for event in loop.events], ["actor_round", "replan"])
        self.assertEqual(self.table_count("agent_loop_events"), 2)
        self.assertEqual(self.table_count("agent_replans"), 1)
        self.assertEqual(self.table_count("model_attempts"), 2)
        self.assertIsNone((await self.fixture.ledger.plan_snapshot(self.identity)).plan)

    async def test_plan_commit_before_graph_save_reopens_without_first_plan_revision(self):
        await self.assert_plan_commit_reentry(refresh_head=False)

    async def test_committed_replan_restores_trigger_after_plan_head_invalidation(self):
        await self.fixture.plan()
        decision = await self.fixture.adopt("actor", {
            "kind": "replan_request", "rationale": "Reorder original work.", "evidence_ids": [],
        })
        async with open_checkpoint_store(self.path) as saver:
            first = await self.dispatch(saver, decision)
        self.assertEqual(first["trigger_ref"], decision.reason_ref)
        loop, _ = await self.fixture.ledger.loop_snapshot(self.identity)
        self.assertEqual([event.kind for event in loop.events], ["actor_round", "replan"])
        self.fixture.current = replace(self.fixture.current, plan=None, step_id=None)
        self.fixture.ledger = self.fixture.restart()
        self.runtime = LedgerDispatchRuntime(self.fixture)
        async with open_checkpoint_store(self.path) as saver:
            replay = await self.dispatch(saver, decision)
        self.assertEqual(replay, first)
        self.assertEqual((await self.fixture.ledger.loop_snapshot(self.identity))[0], loop)
        self.assertEqual(self.table_count("agent_replans"), 1)
        self.assertEqual(self.table_count("agent_plan_invalidations"), 1)
        self.assertEqual(self.table_count("agent_loop_events"), 2)
        self.assertEqual(self.table_count("model_attempts"), 2)

    async def test_stale_replan_without_receipt_does_not_count_or_restore_trigger(self):
        await self.fixture.plan()
        decision = await self.fixture.adopt("actor", {
            "kind": "replan_request", "rationale": "Reorder original work.", "evidence_ids": [],
        })
        self.fixture.current = replace(self.fixture.current, evidence_digest="f" * 64)
        async with open_checkpoint_store(self.path) as saver:
            self.assertEqual(await self.dispatch(saver, decision), {"route": "input_sync"})
        self.assertEqual(self.table_count("agent_replans"), 0)
        self.assertEqual(self.table_count("agent_plan_invalidations"), 0)
        self.assertEqual(self.table_count("agent_loop_events"), 0)

    async def test_plan_commit_with_changed_current_head_routes_to_input_sync(self):
        await self.assert_plan_commit_reentry(refresh_head=True)

    async def test_actual_plan_revision_count_uses_original_basis_and_replays_once(self):
        await self.fixture.plan()
        self.role_basis("planner-revision-assembly", step=None)
        decision = await self.fixture.adopt("planner", {"kind": "plan_proposal", "steps": [{
            "step_id": "inspect-again", "ordinal": 1, "objective": "Inspect revised result", "goal_ids": ["goal"],
            "depends_on": [], "required": True, "acceptance": [asdict(self.fixture.criterion)],
            "constraints": ["preserve"], "capabilities": [],
        }]}, pointer=PlanPointer("plan", 2))
        async with open_checkpoint_store(self.path) as saver:
            first = await self.dispatch(saver, decision)
        self.fixture.ledger = self.fixture.restart()
        self.runtime = LedgerDispatchRuntime(self.fixture)
        async with open_checkpoint_store(self.path) as saver:
            self.assertEqual(await self.dispatch(saver, decision), first)
        loop, _ = await self.fixture.ledger.loop_snapshot(self.identity)
        self.assertEqual([event.event_id for event in loop.events], [decision.source.model_step_id + ":plan-revision"])
        self.assertEqual([event.kind for event in loop.events], ["replan"])
        self.assertEqual(self.table_count("agent_plans"), 2)
        self.assertEqual(self.table_count("agent_plan_invalidations"), 1)
        self.assertEqual(self.table_count("agent_loop_events"), 1)

    async def assert_plan_commit_reentry(self, *, refresh_head):
        decision = await self.fixture.adopt("planner", {"kind": "plan_proposal", "steps": [{
            "step_id": "inspect", "ordinal": 1, "objective": "Inspect result", "goal_ids": ["goal"],
            "depends_on": [], "required": True, "acceptance": [asdict(self.fixture.criterion)],
            "constraints": ["preserve"], "capabilities": [],
        }]}, pointer=PlanPointer("plan", 1))
        state = self.state(decision)
        self.runtime = PlannerCommitRuntime(self.fixture, state)
        async with open_checkpoint_store(self.path) as saver:
            driver = DurableGraphAdapter(compile_run_graph(self.runtime, saver, max_tool_calls=4), saver, self.identity)
            position = await driver.start({"identity": asdict(self.identity), "trigger_ref": "original-trigger",
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
            for _ in range(40):
                if position.next_nodes == ("dispatch_decision",):
                    break
                position = await driver.advance(position)
            else:
                self.fail("Planner dispatch boundary was not reached")
            drained = await driver.stop_and_drain(timeout=5)
            self.assertTrue(drained.driver_stopped and drained.writers_stopped)
        root = self.fixture.model.root
        self.fixture.model.lease.close()
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "tests.agent.test_agent_ledger_composition", "--plan-commit-worker",
                str(root), encode_graph_document(position).decode(),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            line = await asyncio.wait_for(process.stdout.readline(), timeout=25)
            if not line:
                _, errors = await asyncio.wait_for(process.communicate(), timeout=5)
                self.fail("Planner worker exited before committing: " + errors.decode(errors="replace"))
            self.assertEqual(json.loads(line), {"phase": "plan_committed"})
        finally:
            if process is not None:
                if process.returncode is None:
                    process.kill()
                await asyncio.wait_for(process.communicate(), timeout=10)
            lease = DataDirectoryLease(root).__enter__()
            self.addCleanup(lease.close)
            self.fixture.model.lease = self.fixture.scheduler.lease = lease
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(self.table_count("agent_plans"), 1)
        self.assertEqual(self.table_count("agent_loop_events"), 0)
        self.fixture.ledger = self.fixture.restart()
        self.runtime = PlannerCommitRuntime(self.fixture, state, refresh_head=refresh_head)
        async with open_checkpoint_store(self.path) as saver:
            driver = DurableGraphAdapter(compile_run_graph(self.runtime, saver, max_tool_calls=4), saver, self.identity)
            self.assertEqual(await driver.inspect(), position)
            saved = await driver.graph.aget_state(driver.config)
            self.assertEqual(saved.values["trigger_ref"], "original-trigger")
            self.assertEqual(saved.next, ("dispatch_decision",))
            resumed = await driver.advance(position)
            self.assertEqual(resumed.next_nodes, ("input_sync",))
            self.assertEqual((await driver.graph.aget_state(driver.config)).values["route"], "input_sync")
            await driver.stop_and_drain(timeout=5)
        self.assertEqual(self.table_count("agent_plans"), 1)
        self.assertEqual(self.table_count("agent_loop_events"), 0)
        self.assertEqual(self.table_count("agent_plan_invalidations"), 0)
        self.assertEqual(self.table_count("model_attempts"), 1)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--plan-commit-worker":
        asyncio.run(plan_commit_worker(Path(sys.argv[2]), sys.argv[3].encode()))
    else:
        unittest.main()
